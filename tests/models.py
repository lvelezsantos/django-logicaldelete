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


class Nota(LogicalModel):
    """Leaf model: nothing points to it, so it takes the fast delete path."""
    alumno = models.ForeignKey(Alumno, on_delete=models.CASCADE)


class Archivo(models.Model):
    """Not logical and leaf."""
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE)


class Carpeta(models.Model):
    """Not logical, with rows that depend on it."""
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE)


class Hoja(models.Model):
    carpeta = models.ForeignKey(Carpeta, on_delete=models.CASCADE)
