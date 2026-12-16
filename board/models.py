from django.db import models


class Account(models.Model):
    name = models.CharField(max_length=64, unique=True)
    email = models.EmailField(unique=True)
    password_hash = models.CharField(max_length=256)

    class Meta:
        db_table = "accounts"


class Comment(models.Model):
    publication_key = models.CharField(max_length=64, unique=True, null=True)
    publication_hash = models.CharField(max_length=64, null=True)
    author = models.ForeignKey(Account, null=True, on_delete=models.SET_NULL)
    name = models.CharField(max_length=64)
    email = models.EmailField()
    home = models.CharField(max_length=500)
    created = models.BigIntegerField()
    parent = models.ForeignKey("self", null=True, on_delete=models.CASCADE, db_column="parent")
    root = models.IntegerField(null=True)
    body = models.TextField()
    attachment = models.TextField()
    ip = models.CharField(max_length=64)
    agent = models.CharField(max_length=512)

    class Meta:
        db_table = "comments"
        indexes = [models.Index(fields=["root", field]) for field in ("created", "name", "email")]
