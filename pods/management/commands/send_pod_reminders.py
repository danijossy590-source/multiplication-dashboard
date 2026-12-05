from datetime import timedelta, timezone as datetime_timezone

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.utils import notify_user
from pods.models import PodDailyCheckIn, PodMeeting, PodMember, PodReminderDelivery


class Command(BaseCommand):
    help = 'Send due in-app Pod meeting and daily check-in reminders.'

    def handle(self, *args, **options):
        now = timezone.now()
        meeting_count = self._send_meeting_reminders(now)
        checkin_count = self._send_checkin_reminders(now)
        self.stdout.write(
            self.style.SUCCESS(
                f'Sent {meeting_count} meeting and {checkin_count} check-in reminders.'
            )
        )

    def _send_meeting_reminders(self, now):
        upcoming_meetings = PodMeeting.objects.filter(
            pod__status='active',
            scheduled_at__gt=now,
            scheduled_at__lte=now + timedelta(days=1),
        ).select_related('pod')
        sent = 0
        for meeting in upcoming_meetings:
            members = PodMember.objects.filter(
                pod=meeting.pod,
                user__is_active=True,
                meeting_reminders_enabled=True,
            ).select_related('user')
            for member in members:
                if self._deliver(
                    member,
                    f'meeting:{meeting.pk}',
                    f'Upcoming Pod meeting: {meeting.title}',
                    f'{meeting.pod.name} has a meeting scheduled within the next day.',
                    f'/pods/{meeting.pod_id}/meetings/{meeting.pk}/',
                ):
                    sent += 1
        return sent

    def _send_checkin_reminders(self, now):
        if now.astimezone(datetime_timezone.utc).hour < 20:
            return 0

        today = now.astimezone(datetime_timezone.utc).date()
        members = PodMember.objects.filter(
            pod__status='active',
            pod__daily_checkins_enabled=True,
            user__is_active=True,
            checkin_reminders_enabled=True,
        ).select_related('pod', 'user')
        sent = 0
        for member in members:
            if PodDailyCheckIn.objects.filter(
                pod_id=member.pod_id,
                user_id=member.user_id,
                date=today,
            ).exists():
                continue
            if self._deliver(
                member,
                f'checkin:{today.isoformat()}',
                'Daily Pod check-in',
                f'Record your prayer time and devotional study for {member.pod.name}.',
                f'/pods/{member.pod_id}/',
            ):
                sent += 1
        return sent

    @staticmethod
    def _deliver(member, reminder_key, title, message, related_url):
        with transaction.atomic():
            _, created = PodReminderDelivery.objects.get_or_create(
                member=member,
                reminder_key=reminder_key,
            )
            if not created:
                return False
            notify_user(member.user, title, message, related_url)
        return True
