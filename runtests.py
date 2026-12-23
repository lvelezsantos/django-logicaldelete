#!/usr/bin/env python
"""
Pruebas con el runner de Django sobre SQLite en memoria: python runtests.py
DEFAULT_AUTO_FIELD se puede cambiar con la variable de entorno del mismo nombre.
"""
import os
import sys

import django
from django.conf import settings
from django.test.utils import get_runner

settings.configure(
    SECRET_KEY='tests',
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    INSTALLED_APPS=[
        'django.contrib.auth',
        'django.contrib.contenttypes',
        'django.contrib.sessions',
        'django.contrib.messages',
        'django.contrib.sites',
        'django.contrib.admin',
        'logicaldelete',
        'tests',
    ],
    MIDDLEWARE=[
        'django.contrib.sessions.middleware.SessionMiddleware',
        'django.middleware.common.CommonMiddleware',
        'django.middleware.csrf.CsrfViewMiddleware',
        'django.contrib.auth.middleware.AuthenticationMiddleware',
        'django.contrib.messages.middleware.MessageMiddleware',
    ],
    TEMPLATES=[{
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'APP_DIRS': True,
        'OPTIONS': {'context_processors': [
            'django.template.context_processors.request',
            'django.contrib.auth.context_processors.auth',
            'django.contrib.messages.context_processors.messages',
        ]},
    }],
    ROOT_URLCONF='tests_urls',
    STATIC_URL='/static/',
    SITE_ID=1,
    USE_TZ=False,
    DEFAULT_AUTO_FIELD=os.environ.get('DEFAULT_AUTO_FIELD', 'django.db.models.AutoField'),
    PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'],
)

if __name__ == '__main__':
    django.setup()
    runner = get_runner(settings)(verbosity=1)
    sys.exit(bool(runner.run_tests(sys.argv[1:] or ['tests.tests'])))
