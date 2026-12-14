from django.db import models

class Comment(models.Model):
    name = models.CharField(max_length=64)
    email = models.EmailField()
    home = models.CharField(max_length=500)
    created = models.BigIntegerField()
    parent = models.ForeignKey("self", null=True, on_delete=models.CASCADE, db_column="parent")
    root = models.IntegerField(null=True)
    body = models.TextField()
    attachment = models.TextField()
    ip = models.GenericIPAddressField()
    agent = models.CharField(max_length=512)

    class Meta:
        db_table = "comments"
        indexes = [models.Index(fields=["root", field]) for field in ("created", "name", "email")]
