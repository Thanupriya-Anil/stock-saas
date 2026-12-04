from django.contrib import admin

from apps.accounts.models import Company, Invitation, User

admin.site.register(Company)
admin.site.register(User)
admin.site.register(Invitation)
