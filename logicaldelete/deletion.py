# -*- coding: utf-8; -*-
from collections import Counter
from operator import attrgetter

import django
from django.core.exceptions import FieldDoesNotExist
from django.db import transaction, models
from django.db.models.deletion import Collector, sql, signals
from django.db.models.sql.constants import GET_ITERATOR_CHUNK_SIZE
from django.utils.timezone import now
from functools import partial, reduce
from operator import attrgetter, or_



class LogicalDeleteOptions(object):
    """
    Options class for LogicalDeleteModelBase.
    """

    delete_related = True
    safe_deletion = True
    delete_batches = False

    def __init__(self, opts):
        if opts:
            for key, value in opts.__dict__.iteritems():
                setattr(self, key, value)


def is_logical(model):
    """
    True if the rows of the model can be marked as deleted.
    """
    try:
        model._meta.get_field('date_removed')
    except FieldDoesNotExist:
        return False
    return True


class LogicalDeleteCollector(Collector):
    """
    Marks rows with date_removed. It never sends a DELETE: the rows of models
    without date_removed reached by the cascade are left as they are.
    """

    # Dates of the objects being restored; None restores whatever is deleted.
    restore_dates = None

    def _mark(self, queryset, date_removed):
        """
        Mark (or restore) the rows and return how many changed.

        Rows deleted before keep their date. Restoring only brings back what
        was deleted together with the origin, which shares its date.
        """
        if not is_logical(queryset.model):
            return 0
        if date_removed is not None:
            queryset = queryset.filter(date_removed__isnull=True)
        elif self.restore_dates is None:
            queryset = queryset.filter(date_removed__isnull=False)
        else:
            queryset = queryset.filter(date_removed__in=self.restore_dates)
        return queryset.using(self.using).order_by().update(date_removed=date_removed)

    def _field_updates_items(self):
        """
        Pairs of ((field, value), [instances, ...]), as Django 4.2+ stores them.
        """
        if django.VERSION >= (4, 2):
            return self.field_updates.items()

        # Django 4.1: {model: {(field, value): {instances}}}
        return [
            (field_value, [instances])
            for updates in self.field_updates.values()
            for field_value, instances in updates.items()
        ]

    def delete_undelete(self, date_removed):
        # sort instance collections
        for model, instances in self.data.items():
            self.data[model] = sorted(instances, key=attrgetter("pk"))

        # if possible, bring the models in an order suitable for databases that
        # don't support transactions or cannot defer constraint checks until the
        # end of a transaction.
        self.sort()
        # number of objects deleted for each model label
        deleted_counter = Counter()

        # Optimize for the case with a single obj and no dependencies
        if len(self.data) == 1 and len(instances) == 1:
            instance = list(instances)[0]
            if self.can_fast_delete(instance):
                with transaction.mark_for_rollback_on_error(self.using):
                    # Changed delete for update for can logical delete the instance
                    count = self._mark(
                        model._base_manager.filter(pk=instance.pk), date_removed
                    )
                self._update_instance(instance, date_removed)
                return count, {model._meta.label: count}

        with transaction.atomic(using=self.using, savepoint=False):
            # send pre_delete signals
            for model, obj in self.instances_with_model():
                if is_logical(model) and not model._meta.auto_created:
                    signals.pre_delete.send(
                        sender=model,
                        instance=obj,
                        using=self.using,
                        origin=self.origin,
                    )

            # fast deletes
            for qs in self.fast_deletes:
                count = self._mark(qs, date_removed)
                if count:
                    deleted_counter[qs.model._meta.label] += count

            # update fields (SET_NULL...). Restoring must not clear relations.
            field_updates = self._field_updates_items() if date_removed is not None else ()
            for (field, value), instances_list in field_updates:
                updates = []
                objs = []
                for instances in instances_list:
                    if (
                            isinstance(instances, models.QuerySet)
                            and instances._result_cache is None
                    ):
                        updates.append(instances)
                    else:
                        objs.extend(instances)
                if updates:
                    combined_updates = reduce(or_, updates)
                    combined_updates.update(**{field.name: value})
                if objs:
                    model = objs[0].__class__
                    query = sql.UpdateQuery(model)
                    query.update_batch(
                        list({obj.pk for obj in objs}), {field.name: value}, self.using
                    )

            # reverse instance collections
            for instances in self.data.values():
                instances.reverse()

            # delete instances
            for model, instances in self.data.items():
                if not is_logical(model):
                    continue
                pk_list = [obj.pk for obj in instances]
                count = 0
                for i in range(0, len(pk_list), GET_ITERATOR_CHUNK_SIZE):
                    count += self._mark(
                        model._base_manager.filter(
                            pk__in=pk_list[i:i + GET_ITERATOR_CHUNK_SIZE]
                        ),
                        date_removed,
                    )
                if count:
                    deleted_counter[model._meta.label] += count

                if not model._meta.auto_created:
                    for obj in instances:
                        signals.post_delete.send(
                            sender=model,
                            instance=obj,
                            using=self.using,
                            origin=self.origin,
                        )

        for model, instances in self.data.items():
            if is_logical(model):
                for instance in instances:
                    self._update_instance(instance, date_removed)
        return sum(deleted_counter.values()), dict(deleted_counter)

    def _update_instance(self, instance, date_removed):
        """
        Like Django, a deleted instance loses its pk. A restored one keeps it:
        without it, a later save() would create another row.
        """
        if date_removed is None:
            instance.date_removed = None
        else:
            setattr(instance, instance._meta.pk.attname, None)

    def delete(self):
        return self.delete_undelete(date_removed=now())

    def undelete(self):
        origin = self.origin
        if isinstance(origin, models.Model):
            origin = type(origin)._base_manager.using(self.using).filter(pk=origin.pk)
        if origin is not None:
            self.restore_dates = set(
                origin.order_by().values_list('date_removed', flat=True)
            ) - {None}
        return self.delete_undelete(date_removed=None)

    def recover(self):
        self.undelete()
