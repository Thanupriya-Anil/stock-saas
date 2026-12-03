from django.contrib import admin

from apps.accounts.models import Company, User

admin.site.register(Company)
admin.site.register(User)
