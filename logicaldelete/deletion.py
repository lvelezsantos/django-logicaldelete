# -*- coding: utf-8; -*-
from collections import Counter
from operator import attrgetter

import django
from django.core.exceptions import FieldDoesNotExist
from django.db import transaction, models
from django.db.models.deletion import Collector, sql, signals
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


class LogicalDeleteCollector(Collector):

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
                    count = sql.UpdateQuery(model).update_batch(
                        [instance.pk], {"date_removed": date_removed}, self.using
                    )
                setattr(instance, model._meta.pk.attname, None)
                return count, {model._meta.label: count}

        with transaction.atomic(using=self.using, savepoint=False):
            # send pre_delete signals
            for model, obj in self.instances_with_model():
                if not model._meta.auto_created:
                    signals.pre_delete.send(
                        sender=model,
                        instance=obj,
                        using=self.using,
                        origin=self.origin,
                    )

            # fast deletes
            for qs in self.fast_deletes:
                # We avoid to send an error when I try to update tables in many to many relationships
                try:
                    count = qs.update(date_removed=date_removed, using=self.using)
                except FieldDoesNotExist:
                    count = None

                if count:
                    deleted_counter[qs.model._meta.label] += count

            # update fields
            for (field, value), instances_list in self._field_updates_items():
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
                query = sql.UpdateQuery(model)
                pk_list = [obj.pk for obj in instances]
                query.update_batch(pk_list, {'date_removed': date_removed}, self.using)
                count = len(pk_list)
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
            for instance in instances:
                setattr(instance, model._meta.pk.attname, None)
        return sum(deleted_counter.values()), dict(deleted_counter)

    def delete(self):
        return self.delete_undelete(date_removed=now())

    def undelete(self):
        return self.delete_undelete(date_removed=None)

    def recover(self):
        self.undelete()