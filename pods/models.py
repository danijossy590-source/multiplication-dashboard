import secrets

from django.db import models
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db.models import Q
from django.utils import timezone
from .storage import GoogleDriveStorage

pod_book_storage = GoogleDriveStorage()

class Pod(models.Model):
    """
    Represents an intimate small group (Pod) for discipleship.
    """
    STATUS_CHOICES = (
        ('active', 'Active'),
        ('paused', 'Paused'),
        ('archived', 'Archived'),
    )

    name = models.CharField(max_length=150, help_text="e.g., Faith Walk Pod Alpha")
    description = models.TextField(blank=True, null=True, help_text="Brief purpose or focus of this pod")
    leader = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='leading_pods',
        help_text="The primary leader/mentor of this Pod"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='created_pods',
        null=True,
        blank=True,
    )
    join_code = models.CharField(max_length=24, unique=True, blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    group_chat_enabled = models.BooleanField(
        'Pod group chat',
        default=False,
        help_text='Allow members to use the shared Pod chat.',
    )
    private_chat_enabled = models.BooleanField(
        'Private member-to-leader chat',
        default=False,
        help_text='Allow members to message their Pod leader privately.',
    )
    meetings_enabled = models.BooleanField(
        'Meetings',
        default=False,
        help_text='Allow members to schedule and manage Pod meetings.',
    )
    book_club_enabled = models.BooleanField(
        'Book club and reviews',
        default=False,
        help_text='Allow book assignments, reading progress, and reviews.',
    )
    daily_checkins_enabled = models.BooleanField(
        default=False,
        verbose_name='Daily prayer and devotional check-ins',
        help_text='Allow Pod members to record daily prayer time and devotional notes.',
    )
    learning_space_enabled = models.BooleanField(
        'Pod learning space',
        default=False,
        help_text='Allow announcements, prayer requests, weekly goals, and resources.',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def _new_join_code(self):
        while True:
            code = secrets.token_urlsafe(12)
            if not Pod.objects.filter(join_code=code).exclude(pk=self.pk).exists():
                return code

    def save(self, *args, **kwargs):
        if not self.join_code:
            self.join_code = self._new_join_code()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'join_code'}
        super().save(*args, **kwargs)

    def rotate_join_code(self):
        self.join_code = self._new_join_code()
        self.save(update_fields=['join_code'])
        return self.join_code

    def __str__(self):
        return f"{self.name} (Leader: {self.leader.username})"


class PodMember(models.Model):
    """
    Links users to Pods with specific roles.
    Allows a user to have different roles in different Pods.
    """
    ROLE_CHOICES = (
        ('MEMBER', 'Member / Disciple'),
        ('APPRENTICE', 'Apprentice Leader'),
        ('LEADER', 'Primary Leader'),
    )

    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='memberships')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='pod_memberships')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='MEMBER')
    meeting_reminders_enabled = models.BooleanField(default=True)
    lesson_notifications_enabled = models.BooleanField(default=True)
    checkin_reminders_enabled = models.BooleanField(default=True)
    announcement_notifications_enabled = models.BooleanField(default=True)
    discussion_notifications_enabled = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Prevents a user from being added to the same Pod twice
        unique_together = ('pod', 'user')

    def __str__(self):
        return f"{self.user.username} in {self.pod.name} as {self.get_role_display()}"


class ApprenticeOversight(models.Model):
    """
    Connects a primary mentor to a Pod led by their apprentice.
    Gives the primary mentor silent read-only oversight.
    """
    mentor = models.ForeignKey(
        settings.AUTH_USER_MODEL, 
        on_delete=models.CASCADE, 
        related_name='overseeing_pods',
        help_text="The senior mentor giving oversight"
    )
    apprentice_pod = models.ForeignKey(
        Pod, 
        on_delete=models.CASCADE, 
        related_name='oversights',
        help_text="The Pod led by the apprentice"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('mentor', 'apprentice_pod')

    def __str__(self):
        return f"Mentor {self.mentor.username} overseeing Pod '{self.apprentice_pod.name}'"


class PodMentor(models.Model):
    """A mentor assigned to participate in a Pod."""
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='mentors')
    mentor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='mentored_pods',
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('pod', 'mentor')

    def __str__(self):
        return f"{self.mentor.username} mentoring {self.pod.name}"


class PodMessage(models.Model):
    """A message posted to a Pod's group chat."""
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='messages')
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_messages',
    )
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Message from {self.author.username} in {self.pod.name}"


class PodPrivateMessage(models.Model):
    """A private conversation between one Pod member and its leader."""
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='private_messages')
    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_private_messages',
    )
    sender = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='sent_pod_private_messages',
    )
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['pod', 'member', 'created_at']),
        ]

    def __str__(self):
        return f'Private message in {self.pod.name} from {self.sender.username}'


class PodDailyCheckIn(models.Model):
    """A member's private daily prayer and devotional check-in for a Pod."""
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='daily_checkins')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_daily_checkins',
    )
    date = models.DateField()
    prayer_hours = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(24)],
    )
    prayer_minutes = models.PositiveSmallIntegerField(
        default=0,
        validators=[MaxValueValidator(59)],
    )
    devotional_notes = models.TextField(blank=True, max_length=5000)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', 'user__username']
        constraints = [
            models.UniqueConstraint(
                fields=['pod', 'user', 'date'],
                name='unique_pod_user_daily_checkin',
            ),
            models.CheckConstraint(
                condition=Q(prayer_hours__lte=24),
                name='pod_checkin_prayer_hours_max_24',
            ),
            models.CheckConstraint(
                condition=Q(prayer_minutes__lte=59),
                name='pod_checkin_prayer_minutes_max_59',
            ),
        ]
        indexes = [
            models.Index(fields=['pod', 'date']),
        ]

    def __str__(self):
        return f'{self.user.username}: {self.pod.name} ({self.date})'


class PodMeeting(models.Model):
    """A scheduled meeting for Pod members."""
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='meetings')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_pod_meetings',
    )
    title = models.CharField(max_length=150)
    details = models.TextField(blank=True)
    follow_up_notes = models.TextField(blank=True)
    scheduled_at = models.DateTimeField()
    meeting_url = models.URLField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['scheduled_at']

    def __str__(self):
        return f"{self.title} - {self.pod.name}"


class PodMeetingAttendance(models.Model):
    meeting = models.ForeignKey(
        PodMeeting,
        on_delete=models.CASCADE,
        related_name='attendance_records',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_meeting_attendance',
    )
    attended = models.BooleanField(default=False)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='marked_pod_attendance',
    )
    marked_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['meeting', 'user'],
                name='unique_pod_meeting_attendance',
            ),
        ]


class PodMeetingActionItem(models.Model):
    meeting = models.ForeignKey(
        PodMeeting,
        on_delete=models.CASCADE,
        related_name='action_items',
    )
    title = models.CharField(max_length=200)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_meeting_action_items',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_pod_meeting_action_items',
    )
    due_date = models.DateField(null=True, blank=True)
    is_complete = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['is_complete', 'due_date', 'created_at']

    def __str__(self):
        return f'{self.title} - {self.meeting}'


class PodMeetingComment(models.Model):
    meeting = models.ForeignKey(
        PodMeeting,
        on_delete=models.CASCADE,
        related_name='comments',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_meeting_comments',
    )
    body = models.TextField(max_length=3000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f'Comment on {self.meeting} by {self.author.username}'


class PodAnnouncement(models.Model):
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='announcements')
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='pod_announcements',
    )
    title = models.CharField(max_length=200)
    body = models.TextField(max_length=5000)
    call_url = models.URLField(max_length=500, blank=True)
    is_pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-is_pinned', '-created_at']

    def __str__(self):
        return f'{self.title} - {self.pod.name}'


class PodPrayerRequest(models.Model):
    VISIBILITY_CHOICES = (
        ('pod', 'Share with the Pod'),
        ('leader', 'Only me and the Pod leader'),
    )
    STATUS_CHOICES = (
        ('open', 'Open'),
        ('answered', 'Answered'),
    )

    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='prayer_requests')
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_prayer_requests',
    )
    title = models.CharField(max_length=200)
    body = models.TextField(max_length=3000)
    visibility = models.CharField(max_length=10, choices=VISIBILITY_CHOICES, default='pod')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='open')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f'{self.title} - {self.pod.name}'


class PodWeeklyGoal(models.Model):
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='weekly_goals')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_weekly_goals',
    )
    week_start = models.DateField()
    goal = models.TextField(max_length=2000)
    reflection = models.TextField(max_length=3000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-week_start', 'user__username']
        constraints = [
            models.UniqueConstraint(
                fields=['pod', 'user', 'week_start'],
                name='unique_pod_member_weekly_goal',
            ),
        ]

    def __str__(self):
        return f'{self.user.username}: {self.pod.name} ({self.week_start})'


class PodResource(models.Model):
    RESOURCE_TYPES = (
        ('link', 'Link'),
        ('note', 'Study note'),
    )

    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='resources')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='created_pod_resources',
    )
    title = models.CharField(max_length=200)
    resource_type = models.CharField(max_length=10, choices=RESOURCE_TYPES)
    url = models.URLField(blank=True)
    notes = models.TextField(blank=True, max_length=5000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} - {self.pod.name}'


class PodReminderDelivery(models.Model):
    member = models.ForeignKey(
        PodMember,
        on_delete=models.CASCADE,
        related_name='reminder_deliveries',
    )
    reminder_key = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['member', 'reminder_key'],
                name='unique_pod_member_reminder_delivery',
            ),
        ]


class PodBook(models.Model):
    """A book assignment and reading schedule for a Pod."""
    pod = models.ForeignKey(Pod, on_delete=models.CASCADE, related_name='reading_books')
    title = models.CharField(max_length=200)
    document = models.FileField(
        upload_to='pods/books/',
        storage=pod_book_storage,
        max_length=512,
    )
    reader_pdf = models.FileField(
        upload_to='pods/books/readers/',
        blank=True,
        storage=pod_book_storage,
        max_length=512,
    )
    duration_weeks = models.PositiveSmallIntegerField(
        default=4,
        validators=[MinValueValidator(1), MaxValueValidator(52)],
    )
    started_on = models.DateField(default=timezone.localdate)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='assigned_pod_books',
    )
    is_current = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['pod'],
                condition=Q(is_current=True),
                name='unique_pod_current_book',
            ),
        ]

    def __str__(self):
        return f'{self.title} - {self.pod.name}'


class PodBookSection(models.Model):
    book = models.ForeignKey(PodBook, on_delete=models.CASCADE, related_name='sections')
    week_number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=200)
    start_page = models.PositiveSmallIntegerField()
    end_page = models.PositiveSmallIntegerField()

    class Meta:
        ordering = ['week_number', 'id']
        constraints = [
            models.UniqueConstraint(
                fields=['book', 'week_number'],
                name='unique_pod_book_week_section',
            ),
        ]

    def __str__(self):
        return f'{self.book.title}: week {self.week_number} - {self.title}'


class PodBookSectionProgress(models.Model):
    section = models.ForeignKey(
        PodBookSection,
        on_delete=models.CASCADE,
        related_name='progress_records',
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_book_section_progress',
    )
    completed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['section', 'user'],
                name='unique_pod_book_section_progress',
            ),
        ]

    def __str__(self):
        return f'{self.user.username} completed {self.section}'


class PodBookReview(models.Model):
    """A participant's weekly review of a Pod book."""
    book = models.ForeignKey(PodBook, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='pod_book_reviews',
    )
    week_number = models.PositiveSmallIntegerField()
    review = models.TextField(max_length=5000)
    submitted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['week_number', 'submitted_at']
        constraints = [
            models.UniqueConstraint(
                fields=['book', 'user', 'week_number'],
                name='unique_pod_book_week_review',
            ),
        ]

    def __str__(self):
        return f'{self.user.username}: {self.book.title} (week {self.week_number})'


class PodBookReviewComment(models.Model):
    """A Pod participant's comment or nested reply on a weekly review."""
    review = models.ForeignKey(
        PodBookReview,
        on_delete=models.CASCADE,
        related_name='comments',
    )
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        related_name='replies',
        blank=True,
        null=True,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='pod_book_review_comments',
        blank=True,
        null=True,
    )
    body = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f'Comment on {self.review}'