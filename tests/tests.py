import warnings
from importlib import import_module

from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.auth.models import User
from django.core.management import call_command
from django.template.loader import get_template
from django.test import TestCase

from logicaldelete.models import LOGICAL_DELETION, LOGICAL_RESTORE

from tests.models import Alumno, Aula, Curso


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
