from django.contrib.auth.models import AbstractUser
from django.db import models


class CustomUser(AbstractUser):
    ROLE_CHOICES = (
        ('admin', 'Admin'),
        ('mentor', 'Mentor'),
        ('mentee', 'Mentee'),
    )
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default='mentee')
    bio = models.TextField(blank=True, null=True)
    phone_number = models.CharField(max_length=15, blank=True, null=True)

    def save(self, *args, **kwargs):
        admin_values = {
            'role': 'admin',
            'is_staff': True,
            'is_superuser': True,
        }
        synchronized_fields = set()
        if self.role == 'admin' or self.is_staff or self.is_superuser:
            for field, value in admin_values.items():
                if getattr(self, field) != value:
                    setattr(self, field, value)
                    synchronized_fields.add(field)

        update_fields = kwargs.get('update_fields')
        if update_fields is not None and synchronized_fields:
            kwargs['update_fields'] = set(update_fields) | synchronized_fields

        super().save(*args, **kwargs)

    def __str__(self):
        return self.username


class Notification(models.Model):
    class Category(models.TextChoices):
        GENERAL = 'general', 'General'
        CHAT = 'chat', 'Chat'

    user = models.ForeignKey(CustomUser, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=200)
    message = models.TextField()
    related_url = models.CharField(max_length=255, blank=True, default='')
    category = models.CharField(
        max_length=10,
        choices=Category.choices,
        default=Category.GENERAL,
    )
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user.username}: {self.title}'


class Mentorship(models.Model):
    mentor = models.ForeignKey(
        CustomUser, 
        on_delete=models.CASCADE, 
        related_name='mentorship_mentors'
    )
    mentee = models.ForeignKey(
        CustomUser, 
        on_delete=models.CASCADE, 
        related_name='mentorship_mentees'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('mentor', 'mentee')

    def __str__(self):
        return f"{self.mentor.username} -> {self.mentee.username}"


class PlatformConference(models.Model):
    """Platform-wide conference announcement with an optional external or instant call link."""

    title = models.CharField(max_length=200)
    summary = models.TextField(blank=True)
    scheduled_at = models.DateTimeField()
    call_url = models.URLField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_conferences',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['scheduled_at', '-created_at']

    def __str__(self):
        return self.title


class SignupRecoveryRequest(models.Model):
    class Status(models.TextChoices):
        PENDING_REVIEW = 'pending_review', 'Pending admin review'
        SIGNUP_EMAIL_SENT = 'signup_email_sent', 'Signup instructions emailed'
        EMAIL_FAILED = 'email_failed', 'Follow-up email failed'
        APPROVED = 'approved', 'Approved'
        ALREADY_ACTIVE = 'already_active', 'Account already active'

    username = models.CharField(max_length=150)
    email = models.EmailField()
    matched_user = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='signup_recovery_requests',
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_REVIEW,
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(
        CustomUser,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reviewed_signup_recovery_requests',
    )

    class Meta:
        ordering = ['-submitted_at']

    def __str__(self):
        return f'{self.username} ({self.email}) - {self.get_status_display()}'