from django.db import models

from logicaldelete.models import LogicalModel


class Curso(LogicalModel):
    nombre = models.CharField(max_length=20)

    def __str__(self):
        return self.nombre


class Alumno(LogicalModel):
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE)


class Aula(LogicalModel):
    curso = models.ForeignKey(Curso, null=True, on_delete=models.SET_NULL)
