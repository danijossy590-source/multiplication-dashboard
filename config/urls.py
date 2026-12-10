"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from accounts.views import (
    admin_dashboard,
    admin_users,
    conference_create_view,
    conference_delete_view,
    conference_edit_view,
    conference_list_view,
    landing_view,
)

urlpatterns = [
    path('', landing_view, name='landing'),
    path('conferences/', conference_list_view, name='conference_list'),
    path('conferences/create/', conference_create_view, name='conference_create'),
    path('conferences/<int:conference_id>/edit/', conference_edit_view, name='conference_edit'),
    path('conferences/<int:conference_id>/delete/', conference_delete_view, name='conference_delete'),

    path('admin/', admin_dashboard, name='admin_dashboard'),
    path('django-admin/', admin.site.urls),
    path('admin/users/', admin_users, name='admin_users'),
    path('accounts/', include('accounts.urls')),
    path('questions/', include('community.urls')),
    path('pods/', include('pods.urls')), 
    path('curriculum/', include('curriculum.urls')),
    path('growth/', include('growth.urls')),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
