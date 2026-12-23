from django.contrib import admin
from django.urls import path

from logicaldelete.admin import LogicalModelAdmin
from tests.models import Curso

site = admin.AdminSite(name='admin')
site.register(Curso, LogicalModelAdmin)

urlpatterns = [path('admin/', site.urls)]
