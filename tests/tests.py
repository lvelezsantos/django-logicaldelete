import warnings
from importlib import import_module

from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from django.db import connection
from django.db.models.signals import post_delete
from django.template.loader import get_template
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from logicaldelete.models import LOGICAL_DELETION, LOGICAL_RESTORE

from tests.models import Alumno, Archivo, Aula, Carpeta, Curso, Hoja, Nota


class ModelTests(TestCase):

    def test_imports_and_check(self):
        for name in ('actions', 'admin', 'deletion', 'forms', 'managers', 'models', 'query'):
            import_module('logicaldelete.%s' % name)
        for name in ('delete_selected', 'undelete_selected', 'delete_selected_complete'):
            get_template('admin/%s_confirmation.html' % name)
        call_command('check', verbosity=0)

    def test_no_pending_migrations(self):
        call_command('makemigrations', 'logicaldelete', check_changes=True, dry_run=True, verbosity=0)

    def test_delete_and_undelete_instance(self):
        curso = Curso.objects.create(nombre='sexto')
        pk = curso.pk
        curso.delete()

        self.assertFalse(Curso.objects.all().exists())
        curso = Curso.objects.only_deleted().get(pk=pk)
        self.assertFalse(curso.active())

        curso.undelete()
        self.assertTrue(Curso.objects.all().filter(pk=pk).exists())

    def test_cascade_and_set_null(self):
        curso = Curso.objects.create(nombre='sexto')
        alumno = Alumno.objects.create(curso=curso)
        alumno_pk = alumno.pk
        Aula.objects.create(curso=curso)

        Curso.objects.all().delete()

        self.assertIsNone(Aula.objects.everything().get().curso_id)
        self.assertEqual(Curso.objects.only_deleted().count(), 1)
        self.assertEqual(Alumno.objects.everything().filter(pk=alumno_pk).count(), 1)

    def test_delete_complete(self):
        Curso.objects.create(nombre='sexto')
        Curso.objects.everything().delete_complete()
        self.assertEqual(Curso.objects.everything().count(), 0)


class LogicalOnlyTests(TestCase):
    """Deleting marks every row and never sends a DELETE."""

    def setUp(self):
        self.curso = Curso.objects.create(nombre='sexto')
        self.alumno = Alumno.objects.create(curso=self.curso)
        self.notas = [Nota.objects.create(alumno=self.alumno) for _ in range(3)]

    def assertNoDelete(self, function):
        with CaptureQueriesContext(connection) as queries:
            result = function()
        self.assertEqual(
            [q['sql'] for q in queries if q['sql'].upper().startswith('DELETE')], [])
        return result

    def deleted(self, model):
        return model.objects.only_deleted().count()

    def test_queryset_delete_on_a_leaf_model(self):
        result = self.assertNoDelete(
            Nota.objects.filter(pk__in=[n.pk for n in self.notas[:2]]).delete)

        self.assertEqual(result, (2, {'tests.Nota': 2}))
        self.assertEqual(self.deleted(Nota), 2)
        self.assertEqual(list(Nota.objects.all()), [self.notas[2]])

    def test_queryset_delete_through_a_join_and_a_related_manager(self):
        self.assertEqual(Nota.objects.filter(alumno__curso=self.curso).delete()[0], 3)
        Nota.objects.create(alumno=self.alumno)
        self.assertEqual(self.alumno.nota_set.all().delete()[0], 1)
        self.assertEqual(self.deleted(Nota), 4)

    def test_instance_cascade_marks_every_level(self):
        for origin in (Curso.objects.get(), Curso.objects.all()):
            with self.subTest(origin=origin):
                total, rows = self.assertNoDelete(origin.delete)

                self.assertEqual(total, 5)
                self.assertEqual(
                    rows, {'tests.Curso': 1, 'tests.Alumno': 1, 'tests.Nota': 3})
                dates = {
                    date for model in (Curso, Alumno, Nota)
                    for date in model.objects.everything().values_list('date_removed', flat=True)}
                self.assertEqual(len(dates), 1)
                self.assertNotIn(None, dates)
                Curso.objects.only_deleted().undelete()

    def test_models_without_date_removed_are_kept(self):
        carpeta = Carpeta.objects.create(curso=self.curso)
        Hoja.objects.create(carpeta=carpeta)
        Archivo.objects.create(curso=self.curso)
        received = []

        def receiver(sender, **kwargs):
            received.append(sender)

        post_delete.connect(receiver)
        self.addCleanup(post_delete.disconnect, receiver)

        self.assertNoDelete(self.curso.delete)

        self.assertEqual(self.deleted(Curso), 1)
        for model in (Carpeta, Hoja, Archivo):
            self.assertEqual(model.objects.count(), 1)
            self.assertNotIn(model, received)
        self.assertIn(Curso, received)

    def test_undelete_restores_only_what_was_deleted_together(self):
        self.notas[0].delete()
        curso_pk = self.curso.pk
        self.curso.delete()

        curso = Curso.objects.only_deleted().get(pk=curso_pk)
        curso.undelete()

        self.assertEqual(curso.pk, curso_pk)
        self.assertTrue(curso.active())
        self.assertEqual(Alumno.objects.count(), 1)
        self.assertEqual(Nota.objects.all().count(), 2)
        self.assertEqual(self.deleted(Nota), 1)

    def test_undelete_on_a_leaf_queryset(self):
        Nota.objects.all().delete()
        self.assertEqual(Nota.objects.only_deleted().undelete()[0], 3)
        self.assertEqual(Nota.objects.all().count(), 3)

    def test_undelete_keeps_relations(self):
        self.curso.delete()
        curso = Curso.objects.only_deleted().get()
        aula = Aula.objects.create(curso=curso)

        curso.undelete()

        aula.refresh_from_db()
        self.assertEqual(aula.curso_id, curso.pk)

    def test_deleting_twice_keeps_the_first_date(self):
        self.notas[0].delete()
        first = Nota.objects.only_deleted().get()
        self.assertEqual(Nota.objects.everything().get(pk=first.pk).delete()[0], 0)
        self.assertEqual(Nota.objects.only_deleted().get().date_removed, first.date_removed)

    def test_many_rows(self):
        curso = Curso.objects.create(nombre='grande')
        Alumno.objects.bulk_create([Alumno(curso=curso) for _ in range(250)])
        self.assertEqual(curso.delete()[0], 251)
        self.assertEqual(self.deleted(Alumno), 250)


class AdminTests(TestCase):
    url = '/admin/tests/curso/'

    def setUp(self):
        self.client.force_login(User.objects.create_superuser('admin', 'a@a.com', 'x'))
        self.curso = Curso.objects.create(nombre='sexto')

    def action(self, name, deleted=False, **data):
        url = self.url + ('?delete=1' if deleted else '')
        response = self.client.post(url, dict(data, action=name, _selected_action=[self.curso.pk]))
        self.assertIn(response.status_code, (200, 302))
        return response

    def flags(self):
        return list(LogEntry.objects.order_by('pk').values_list('action_flag', flat=True))

    def test_actions_log_and_templates(self):
        with warnings.catch_warnings():
            warnings.filterwarnings('error', message=r'.*log_(action|deletion)')

            self.assertContains(self.action('delete_selected'), 'sexto')
            self.action('delete_selected', post='yes')
            self.assertFalse(Curso.objects.all().exists())

            self.assertTemplateUsed(
                self.action('undelete_selected', deleted=True), 'admin/undelete_selected_confirmation.html')
            self.action('undelete_selected', deleted=True, post='yes')
            self.assertTrue(Curso.objects.all().exists())

            self.assertTemplateUsed(
                self.action('delete_complete'), 'admin/delete_selected_complete_confirmation.html')
            self.action('delete_complete', post='yes')
            self.assertFalse(Curso.objects.everything().exists())

        self.assertEqual(self.flags(), [LOGICAL_DELETION, LOGICAL_RESTORE, DELETION])

    def test_delete_view(self):
        response = self.client.post('%s%s/delete/' % (self.url, self.curso.pk), {'post': 'yes'})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(Curso.objects.only_deleted().count(), 1)
        self.assertEqual(self.flags(), [LOGICAL_DELETION])

    def test_only_superusers_can_delete_completely(self):
        staff = User.objects.create_user('staff', password='x', is_staff=True)
        staff.user_permissions.set(Permission.objects.all())
        self.client.force_login(staff)

        self.action('delete_complete', post='yes')
        self.assertEqual(Curso.objects.all().count(), 1)

        self.action('delete_selected', post='yes')
        self.assertEqual(Curso.objects.only_deleted().count(), 1)
