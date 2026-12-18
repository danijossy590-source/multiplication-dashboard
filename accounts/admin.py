import logging
import smtplib

from anymail.exceptions import AnymailError
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.core.mail import send_mail
from django.urls import reverse
from django.utils import timezone
from .models import (
    CustomUser,
    Mentorship,
    Notification,
    PlatformConference,
    SignupRecoveryRequest,
)
from .forms import AdminUserCreationForm, CustomUserChangeForm

logger = logging.getLogger(__name__)


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    add_form = AdminUserCreationForm
    form = CustomUserChangeForm
    model = CustomUser
    list_display = ['username', 'email', 'role', 'phone_number', 'is_staff', 'is_superuser']
    fieldsets = UserAdmin.fieldsets + (
        ('Extra Fields', {'fields': ('role', 'bio', 'phone_number')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('username', 'email', 'role', 'phone_number', 'bio', 'password1', 'password2'),
        }),
    )

@admin.register(Mentorship)
class MentorshipAdmin(admin.ModelAdmin):
    list_display = ['mentor', 'mentee', 'created_at']

@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ['user', 'title', 'is_read', 'created_at']
    list_filter = ['is_read', 'created_at']
    search_fields = ['title', 'message', 'user__username']


@admin.register(PlatformConference)
class PlatformConferenceAdmin(admin.ModelAdmin):
    list_display = ['title', 'scheduled_at', 'is_active', 'call_url', 'created_by']
    list_filter = ['is_active', 'scheduled_at']
    search_fields = ['title', 'summary', 'call_url']


@admin.register(SignupRecoveryRequest)
class SignupRecoveryRequestAdmin(admin.ModelAdmin):
    list_display = ['username', 'email', 'matched_user', 'status', 'submitted_at']
    list_filter = ['status', 'submitted_at']
    search_fields = ['username', 'email', 'matched_user__username']
    readonly_fields = [
        'username',
        'email',
        'matched_user',
        'status',
        'submitted_at',
        'reviewed_at',
        'reviewed_by',
    ]
    actions = ['approve_matched_requests']

    @admin.action(description='Approve matched requests and activate accounts')
    def approve_matched_requests(self, request, queryset):
        approved = 0
        skipped = 0
        notification_failures = 0

        for recovery_request in queryset.select_related('matched_user'):
            user = recovery_request.matched_user
            if (
                recovery_request.status != SignupRecoveryRequest.Status.PENDING_REVIEW
                or user is None
                or user.is_active
            ):
                skipped += 1
                continue

            user.is_active = True
            user.save(update_fields=['is_active'])
            recovery_request.status = SignupRecoveryRequest.Status.APPROVED
            recovery_request.reviewed_by = request.user
            recovery_request.reviewed_at = timezone.now()
            recovery_request.save(
                update_fields=['status', 'reviewed_by', 'reviewed_at']
            )
            approved += 1

            try:
                send_mail(
                    'Your Multiply account is ready',
                    (
                        f'Hello {user.get_username()},\n\n'
                        'Your account recovery request was approved. You can now sign in here:\n'
                        f'{request.build_absolute_uri(reverse("login"))}'
                    ),
                    None,
                    [user.email],
                    fail_silently=False,
                )
            except (AnymailError, smtplib.SMTPException, OSError):
                logger.exception('Could not send account-recovery approval email.')
                notification_failures += 1

        self.message_user(
            request,
            f'Activated {approved} account(s); skipped {skipped} unmatched or already processed request(s).',
            level=messages.SUCCESS if approved else messages.WARNING,
        )
        if notification_failures:
            self.message_user(
                request,
                f'{notification_failures} approval email(s) could not be sent.',
                level=messages.WARNING,
            )