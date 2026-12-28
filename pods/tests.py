from io import BytesIO, StringIO
import tempfile
from datetime import timedelta, timezone as datetime_timezone
from pathlib import Path
from unittest.mock import Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader, PdfWriter

from accounts.models import CustomUser, Notification
from curriculum.models import Course, Lesson, Module
from .books import prepare_book_document
from .models import (
    ApprenticeOversight,
    Pod,
    PodBook,
    PodBookReviewComment,
    PodBookReview,
    PodBookSection,
    PodBookSectionProgress,
    PodMeeting,
    PodMember,
    PodMessage,
    PodPrivateMessage,
    PodDailyCheckIn,
    PodMentor,
    PodAnnouncement,
    PodPrayerRequest,
    PodWeeklyGoal,
    PodResource,
    PodMeetingAttendance,
    PodMeetingComment,
    PodReminderDelivery,
)


def make_pdf(page_count):
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class PodChatNotificationTests(TestCase):
    def setUp(self):
        self.leader = CustomUser.objects.create_user(
            username='chat-leader',
            password='test-password',
        )
        self.member = CustomUser.objects.create_user(
            username='chat-member',
            password='test-password',
        )
        self.other_member = CustomUser.objects.create_user(
            username='chat-other-member',
            password='test-password',
        )
        self.opted_out_member = CustomUser.objects.create_user(
            username='chat-opted-out',
            password='test-password',
        )
        self.pod = Pod.objects.create(
            name='Chat Notification Pod',
            leader=self.leader,
            group_chat_enabled=True,
            private_chat_enabled=True,
        )
        PodMember.objects.create(pod=self.pod, user=self.leader, role='LEADER')
        PodMember.objects.create(pod=self.pod, user=self.member, role='MEMBER')
        PodMember.objects.create(pod=self.pod, user=self.other_member, role='MEMBER')
        PodMember.objects.create(
            pod=self.pod,
            user=self.opted_out_member,
            role='MEMBER',
            discussion_notifications_enabled=False,
        )

    def test_group_messages_notify_participants_and_respect_preferences(self):
        self.client.force_login(self.member)

        response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'send_message': '1', 'body': 'New group message'},
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        notifications = Notification.objects.filter(
            category=Notification.Category.CHAT,
        )
        self.assertSetEqual(
            set(notifications.values_list('user_id', flat=True)),
            {self.leader.pk, self.other_member.pk},
        )
        self.assertTrue(
            notifications.filter(
                related_url=f'{reverse("pod_detail", args=[self.pod.pk])}#pod-chat',
            ).exists()
        )
        self.client.force_login(self.other_member)
        self.client.get(reverse('pod_detail', args=[self.pod.pk]), secure=True)
        self.assertFalse(
            Notification.objects.filter(
                user=self.other_member,
                category=Notification.Category.CHAT,
                is_read=False,
            ).exists()
        )
        self.assertTrue(
            Notification.objects.filter(
                user=self.leader,
                category=Notification.Category.CHAT,
                is_read=False,
            ).exists()
        )

    def test_private_messages_show_badge_and_are_marked_read_when_opened(self):
        private_chat_url = reverse(
            'pod_private_chat',
            args=[self.pod.pk, self.member.pk],
        )
        self.client.force_login(self.member)
        self.client.post(
            private_chat_url,
            {'body': 'Please reply privately.'},
            secure=True,
        )
        notification = Notification.objects.get(
            user=self.leader,
            category=Notification.Category.CHAT,
        )
        self.assertIn('New private chat', notification.title)

        self.client.force_login(self.leader)
        pod_response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )
        self.assertContains(pod_response, '1 unread chat messages')
        self.assertContains(pod_response, '1 unread private messages')

        chat_response = self.client.get(private_chat_url, secure=True)
        self.assertEqual(chat_response.status_code, 200)
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)
        self.assertNotContains(chat_response, '1 unread chat messages')


class PodBookSectioningTests(TestCase):
    def test_weekly_sections_are_balanced_without_extracting_page_text(self):
        pages = [
            Mock(extract_text=Mock(side_effect=AssertionError('Page text should not be extracted.')))
            for _ in range(4)
        ]
        with patch(
            'pods.books.PdfReader',
            return_value=Mock(is_encrypted=False, pages=pages),
        ):
            _, sections = prepare_book_document(
                SimpleUploadedFile('book.pdf', b'%PDF-test'),
                duration_weeks=2,
            )

        self.assertEqual(
            sections,
            [
                {
                    'week_number': 1,
                    'title': 'Pages 1-2',
                    'start_page': 1,
                    'end_page': 2,
                },
                {
                    'week_number': 2,
                    'title': 'Pages 3-4',
                    'start_page': 3,
                    'end_page': 4,
                },
            ],
        )


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PodPageTests(TestCase):
    def setUp(self):
        self.leader = CustomUser.objects.create_user(
            username='pod-leader',
            email='pod-leader@example.com',
            password='test-password',
            role='mentor',
        )
        self.member = CustomUser.objects.create_user(
            username='pod-member',
            email='pod-member@example.com',
            password='test-password',
        )
        self.pod = Pod.objects.create(
            name='Test Pod',
            leader=self.leader,
            created_by=self.leader,
            group_chat_enabled=True,
            private_chat_enabled=True,
            meetings_enabled=True,
            book_club_enabled=True,
            learning_space_enabled=True,
        )
        PodMember.objects.create(pod=self.pod, user=self.leader, role='LEADER')
        PodMember.objects.create(pod=self.pod, user=self.member, role='MEMBER')

    def test_pod_list_renders_for_member(self):
        self.client.force_login(self.member)

        response = self.client.get(reverse('pod_list'), secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Test Pod')
        self.assertContains(response, 'role="tablist"')
        self.assertContains(response, 'data-tab-key="participating"')

    def test_member_can_open_pod_detail(self):
        self.client.force_login(self.member)

        response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Pod Members')
        self.assertContains(response, 'role="tablist"')
        self.assertContains(response, 'data-tab-panel="members"')

    def test_admin_can_create_pod_with_leader_and_mentors(self):
        admin = CustomUser.objects.create_user(
            username='pod-admin',
            password='test-password',
            is_staff=True,
        )
        mentor = CustomUser.objects.create_user(
            username='pod-mentor',
            password='test-password',
        )
        self.client.force_login(admin)

        response = self.client.post(
            reverse('pod_create'),
            {
                'name': 'Admin Pod',
                'description': 'Created by admin',
                'leader': self.leader.pk,
                'mentors': [mentor.pk],
            },
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        pod = Pod.objects.get(name='Admin Pod')
        self.assertEqual(pod.leader, self.leader)
        self.assertEqual(pod.created_by, admin)
        self.assertFalse(pod.group_chat_enabled)
        self.assertFalse(pod.book_club_enabled)
        self.assertTrue(PodMember.objects.filter(pod=pod, user=self.leader, role='LEADER').exists())
        self.assertTrue(PodMentor.objects.filter(pod=pod, mentor=mentor).exists())
        feature_response = self.client.post(
            reverse('pod_detail', args=[pod.pk]),
            {
                'save_pod_features': '1',
                'group_chat_enabled': 'on',
            },
            secure=True,
        )
        self.assertEqual(feature_response.status_code, 302)
        pod.refresh_from_db()
        self.assertTrue(pod.group_chat_enabled)

    def test_mentees_cannot_create_pods_or_apprentice_pods(self):
        self.client.force_login(self.member)

        create_response = self.client.post(
            reverse('pod_create'),
            {'name': 'Mentee Pod'},
            secure=True,
        )
        launch_response = self.client.get(
            reverse('launch_apprentice'),
            secure=True,
        )

        self.assertEqual(create_response.status_code, 403)
        self.assertEqual(launch_response.status_code, 403)
        self.assertFalse(Pod.objects.filter(name='Mentee Pod').exists())

    def test_mentor_can_choose_features_and_new_pod_features_start_disabled(self):
        mentor = CustomUser.objects.create_user(
            username='feature-mentor',
            password='test-password',
            role='mentor',
        )
        self.client.force_login(mentor)

        response = self.client.post(
            reverse('pod_create'),
            {
                'name': 'Customized Pod',
                'group_chat_enabled': 'on',
                'daily_checkins_enabled': 'on',
                'learning_space_enabled': 'on',
            },
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        pod = Pod.objects.get(name='Customized Pod')
        self.assertEqual(pod.created_by, mentor)
        self.assertTrue(pod.group_chat_enabled)
        self.assertTrue(pod.daily_checkins_enabled)
        self.assertTrue(pod.learning_space_enabled)
        self.assertFalse(pod.private_chat_enabled)
        self.assertFalse(pod.meetings_enabled)
        self.assertFalse(pod.book_club_enabled)

    def test_mentor_can_choose_features_for_an_apprentice_pod(self):
        self.client.force_login(self.leader)

        response = self.client.post(
            reverse('launch_apprentice'),
            {
                'apprentice': self.member.pk,
                'new_pod_name': 'Apprentice Branch',
                'new_pod_description': 'A new branch Pod.',
                'private_chat_enabled': 'on',
            },
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        pod = Pod.objects.get(name='Apprentice Branch')
        self.assertEqual(pod.created_by, self.leader)
        self.assertEqual(pod.leader, self.member)
        self.assertTrue(pod.private_chat_enabled)
        self.assertFalse(pod.group_chat_enabled)
        self.assertFalse(pod.learning_space_enabled)

    def test_only_creator_mentor_or_admin_can_change_pod_features(self):
        self.client.force_login(self.member)
        denied_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'save_pod_features': '1', 'group_chat_enabled': 'on'},
            secure=True,
        )
        self.assertEqual(denied_response.status_code, 403)

        PodMessage.objects.create(
            pod=self.pod,
            author=self.member,
            body='Saved before the feature was disabled.',
        )
        self.client.force_login(self.leader)
        update_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'save_pod_features': '1',
                'private_chat_enabled': 'on',
            },
            secure=True,
        )
        self.assertEqual(update_response.status_code, 302)
        self.pod.refresh_from_db()
        self.assertFalse(self.pod.group_chat_enabled)
        self.assertFalse(self.pod.book_club_enabled)
        self.assertTrue(self.pod.private_chat_enabled)
        self.assertTrue(
            PodMessage.objects.filter(
                pod=self.pod,
                body='Saved before the feature was disabled.',
            ).exists()
        )
        blocked_chat_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'send_message': '1', 'body': 'This should be blocked.'},
            secure=True,
        )
        self.assertEqual(blocked_chat_response.status_code, 403)

    def test_disabled_pod_features_block_direct_routes(self):
        self.pod.group_chat_enabled = False
        self.pod.private_chat_enabled = False
        self.pod.meetings_enabled = False
        self.pod.book_club_enabled = False
        self.pod.learning_space_enabled = False
        self.pod.save(update_fields=[
            'group_chat_enabled',
            'private_chat_enabled',
            'meetings_enabled',
            'book_club_enabled',
            'learning_space_enabled',
        ])
        meeting = PodMeeting.objects.create(
            pod=self.pod,
            created_by=self.leader,
            title='Disabled meeting',
            scheduled_at=timezone.now() + timedelta(days=1),
        )
        book = PodBook.objects.create(
            pod=self.pod,
            title='Disabled book',
            document='pods/books/disabled.pdf',
            assigned_by=self.leader,
        )
        self.client.force_login(self.member)

        private_chat_response = self.client.get(
            reverse('pod_private_chat', args=[self.pod.pk, self.member.pk]),
            secure=True,
        )
        community_response = self.client.get(
            reverse('pod_community', args=[self.pod.pk]),
            secure=True,
        )
        meeting_response = self.client.get(
            reverse('pod_meeting_detail', args=[self.pod.pk, meeting.pk]),
            secure=True,
        )
        book_response = self.client.get(
            reverse('pod_book_file', args=[self.pod.pk, book.pk]),
            secure=True,
        )

        self.assertEqual(private_chat_response.status_code, 403)
        self.assertEqual(community_response.status_code, 403)
        self.assertEqual(meeting_response.status_code, 403)
        self.assertEqual(book_response.status_code, 403)

    def test_mentor_can_create_pod_pod_lesson_and_teach_master_lesson(self):
        mentor = CustomUser.objects.create_user(
            username='independent-mentor',
            password='test-password',
            role='mentor',
        )
        self.client.force_login(mentor)
        create_pod_response = self.client.post(
            reverse('pod_create'),
            {'name': 'Mentor-led Pod', 'description': 'A Pod led by a mentor.'},
            secure=True,
        )
        self.assertEqual(create_pod_response.status_code, 302)
        pod = Pod.objects.get(name='Mentor-led Pod')
        self.assertEqual(pod.leader, mentor)

        lesson_response = self.client.post(
            reverse('lesson_create'),
            {
                'title': 'Mentor Pod lesson',
                'description': 'A lesson for this Pod.',
                'content': 'This is a lesson created for the mentor Pod.',
                'discussion_questions': '',
                'module': '',
                'pod': str(pod.pk),
                'order': '0',
                'is_master_template': '',
                'audio_file': '',
                'pdf_resource': '',
                'exercise_resource': '',
            },
            secure=True,
        )
        self.assertEqual(lesson_response.status_code, 302)
        pod_lesson = Lesson.objects.get(title='Mentor Pod lesson')
        self.assertEqual(pod_lesson.pod, pod)
        self.assertFalse(pod_lesson.is_master_template)

        master_lesson = Lesson.objects.create(
            title='Master lesson to teach',
            content='Master curriculum content.',
            created_by=mentor,
            is_master_template=True,
        )
        teach_response = self.client.post(
            reverse('teach_this', args=[master_lesson.pk]),
            {'target_pod': pod.pk},
            secure=True,
        )
        self.assertEqual(teach_response.status_code, 302)
        taught_lesson = Lesson.objects.get(title='Master lesson to teach (Pod Edition)')
        self.assertEqual(taught_lesson.pod, pod)
        self.assertFalse(taught_lesson.is_master_template)

    def test_admin_can_add_members_and_assign_mentors(self):
        admin = CustomUser.objects.create_user(
            username='pod-admin',
            password='test-password',
            is_staff=True,
        )
        mentor = CustomUser.objects.create_user(
            username='pod-mentor',
            password='test-password',
        )
        self.client.force_login(admin)

        add_member_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'add_member': '1', 'username': 'pod-admin', 'role': 'MEMBER'},
            secure=True,
        )
        assign_mentor_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'assign_mentors': '1', 'mentors': [mentor.pk]},
            secure=True,
        )

        self.assertEqual(add_member_response.status_code, 302)
        self.assertEqual(assign_mentor_response.status_code, 302)
        self.assertTrue(PodMember.objects.filter(pod=self.pod, user=admin).exists())
        self.assertTrue(PodMentor.objects.filter(pod=self.pod, mentor=mentor).exists())

        self.client.force_login(mentor)
        mentor_message_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'send_message': '1', 'body': 'Checking in as the pod mentor.'},
            secure=True,
        )
        self.assertEqual(mentor_message_response.status_code, 302)
        self.assertTrue(PodMessage.objects.filter(pod=self.pod, author=mentor).exists())

    def test_pod_member_can_chat_and_schedule_meeting(self):
        self.client.force_login(self.member)

        message_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'send_message': '1', 'body': 'See you all soon!'},
            secure=True,
        )
        meeting_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'schedule_meeting': '1',
                'title': 'Weekly check-in',
                'details': 'Bring your reflections.',
                'scheduled_at': '2027-01-15T18:30',
                'meeting_url': 'https://example.com/meeting',
            },
            secure=True,
        )

        self.assertEqual(message_response.status_code, 302)
        self.assertEqual(meeting_response.status_code, 302)
        self.assertTrue(PodMessage.objects.filter(pod=self.pod, author=self.member, body='See you all soon!').exists())
        self.assertTrue(PodMeeting.objects.filter(pod=self.pod, title='Weekly check-in').exists())
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {tuple(message.to) for message in mail.outbox},
            {('pod-leader@example.com',), ('pod-member@example.com',)},
        )
        self.assertTrue(all('Weekly check-in' in message.subject for message in mail.outbox))
        self.assertTrue(all('Bring your reflections.' in message.body for message in mail.outbox))

    def test_member_and_leader_can_exchange_private_messages(self):
        private_chat_url = reverse(
            'pod_private_chat',
            args=[self.pod.pk, self.member.pk],
        )
        self.client.force_login(self.member)

        member_response = self.client.post(
            private_chat_url,
            {'body': 'Could we talk about this privately?'},
            secure=True,
        )

        self.assertRedirects(member_response, private_chat_url, fetch_redirect_response=False)
        self.assertTrue(
            PodPrivateMessage.objects.filter(
                pod=self.pod,
                member=self.member,
                sender=self.member,
                body='Could we talk about this privately?',
            ).exists()
        )
        self.client.force_login(self.leader)
        leader_response = self.client.post(
            private_chat_url,
            {'body': 'Of course, let us talk.'},
            secure=True,
        )
        self.assertRedirects(leader_response, private_chat_url, fetch_redirect_response=False)
        page_response = self.client.get(private_chat_url, secure=True)
        self.assertContains(page_response, 'Could we talk about this privately?')
        self.assertContains(page_response, 'Of course, let us talk.')

    def test_leader_can_enable_daily_checkins_and_review_member_entries(self):
        self.client.force_login(self.member)
        pod_url = reverse('pod_detail', args=[self.pod.pk])
        disabled_response = self.client.get(pod_url, secure=True)
        self.assertNotContains(disabled_response, 'Daily prayer and devotional life')

        self.client.force_login(self.leader)
        enable_response = self.client.post(
            pod_url,
            {'toggle_daily_checkins': '1', 'daily_checkins_enabled': 'on'},
            secure=True,
        )
        self.assertRedirects(enable_response, pod_url, fetch_redirect_response=False)
        self.pod.refresh_from_db()
        self.assertTrue(self.pod.daily_checkins_enabled)

        checkin_date = timezone.localdate().isoformat()
        self.client.force_login(self.member)
        member_submit = self.client.post(
            pod_url,
            {
                'save_daily_checkin': '1',
                'date': checkin_date,
                'prayer_hours': '1',
                'prayer_minutes': '20',
                'devotional_notes': 'Studied Psalm 23 and reflected on trust.',
            },
            secure=True,
        )
        self.assertRedirects(
            member_submit,
            f'{pod_url}?date={checkin_date}#daily-checkins',
            fetch_redirect_response=False,
        )
        checkin = PodDailyCheckIn.objects.get(
            pod=self.pod,
            user=self.member,
            date=timezone.localdate(),
        )
        self.assertEqual((checkin.prayer_hours, checkin.prayer_minutes), (1, 20))

        other_member = CustomUser.objects.create_user(
            username='pod-checkin-other',
            password='test-password',
        )
        PodMember.objects.create(pod=self.pod, user=other_member, role='MEMBER')
        PodDailyCheckIn.objects.create(
            pod=self.pod,
            user=other_member,
            date=timezone.localdate(),
            devotional_notes='Private second-member notes.',
        )

        member_page = self.client.get(
            f'{pod_url}?date={checkin_date}',
            secure=True,
        )
        self.assertContains(member_page, 'Studied Psalm 23')
        self.assertNotContains(member_page, 'Private second-member notes.')

        self.client.force_login(self.leader)
        leader_page = self.client.get(
            f'{pod_url}?date={checkin_date}',
            secure=True,
        )
        self.assertContains(leader_page, 'Studied Psalm 23')
        self.assertContains(leader_page, 'Private second-member notes.')

    def test_daily_checkins_can_be_updated_and_future_dates_are_rejected(self):
        self.pod.daily_checkins_enabled = True
        self.pod.save(update_fields=['daily_checkins_enabled'])
        self.client.force_login(self.member)
        pod_url = reverse('pod_detail', args=[self.pod.pk])
        today = timezone.localdate()
        payload = {
            'save_daily_checkin': '1',
            'date': today.isoformat(),
            'prayer_hours': '0',
            'prayer_minutes': '30',
            'devotional_notes': 'First note.',
        }

        self.client.post(pod_url, payload, secure=True)
        payload['devotional_notes'] = 'Updated note.'
        update_response = self.client.post(pod_url, payload, secure=True)
        self.assertEqual(update_response.status_code, 302)
        self.assertEqual(
            PodDailyCheckIn.objects.filter(
                pod=self.pod,
                user=self.member,
                date=today,
            ).count(),
            1,
        )
        self.assertEqual(
            PodDailyCheckIn.objects.get(pod=self.pod, user=self.member, date=today).devotional_notes,
            'Updated note.',
        )

        future_response = self.client.post(
            pod_url,
            {
                **payload,
                'date': (today + timedelta(days=1)).isoformat(),
            },
            secure=True,
        )
        self.assertEqual(future_response.status_code, 200)
        self.assertEqual(PodDailyCheckIn.objects.filter(pod=self.pod, user=self.member).count(), 1)

    def test_non_leader_cannot_enable_daily_checkins(self):
        self.client.force_login(self.member)

        response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'toggle_daily_checkins': '1', 'daily_checkins_enabled': 'on'},
            secure=True,
        )

        self.assertEqual(response.status_code, 403)
        self.pod.refresh_from_db()
        self.assertFalse(self.pod.daily_checkins_enabled)

    def test_private_chat_is_not_visible_to_other_pod_participants_or_outsiders(self):
        other_member = CustomUser.objects.create_user(
            username='pod-other-member',
            password='test-password',
        )
        outsider = CustomUser.objects.create_user(
            username='pod-outsider',
            password='test-password',
        )
        PodMember.objects.create(pod=self.pod, user=other_member, role='MEMBER')
        private_chat_url = reverse(
            'pod_private_chat',
            args=[self.pod.pk, self.member.pk],
        )

        for user in (other_member, outsider):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.get(private_chat_url, secure=True)
                self.assertEqual(response.status_code, 403)

    def test_meeting_is_scheduled_and_email_failure_is_reported(self):
        self.client.force_login(self.member)

        with patch('pods.views.send_mass_mail', side_effect=OSError('SMTP unavailable')):
            response = self.client.post(
                reverse('pod_detail', args=[self.pod.pk]),
                {
                    'schedule_meeting': '1',
                    'title': 'Email outage meeting',
                    'scheduled_at': '2027-01-15T18:30',
                },
                secure=True,
                follow=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            PodMeeting.objects.filter(pod=self.pod, title='Email outage meeting').exists()
        )
        self.assertContains(response, 'we could not send its email notifications')

    def test_pod_leader_can_assign_supported_book_file_and_reading_duration(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.client.force_login(self.leader)

        response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'assign_book': '1',
                'title': 'A Book for the Pod',
                'duration_weeks': '6',
                'document': SimpleUploadedFile(
                    'pod-book.pdf',
                    make_pdf(12),
                    content_type='application/pdf',
                ),
            },
            secure=True,
        )

        self.assertRedirects(
            response,
            reverse('pod_detail', args=[self.pod.pk]),
            fetch_redirect_response=False,
        )
        book = PodBook.objects.get(pod=self.pod, is_current=True)
        self.assertEqual(book.title, 'A Book for the Pod')
        self.assertEqual(book.duration_weeks, 6)
        self.assertTrue(book.document.name.endswith('.pdf'))
        self.assertEqual(book.started_on, timezone.localdate())
        sections = list(book.sections.all())
        self.assertEqual(len(sections), 6)
        self.assertEqual((sections[0].start_page, sections[0].end_page), (1, 2))
        self.assertTrue(book.reader_pdf)

        self.client.force_login(self.member)
        pod_detail_response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )
        self.assertEqual(pod_detail_response.status_code, 200)
        self.assertNotContains(pod_detail_response, 'Week 1: Pages 1-2')
        reader_response = self.client.get(
            reverse('pod_book_read', args=[self.pod.pk, book.pk]),
            secure=True,
        )
        self.assertEqual(reader_response.status_code, 200)
        self.assertContains(reader_response, 'Week 1')
        self.assertContains(reader_response, 'Mark section as read')
        self.assertContains(reader_response, 'id="pod-book-reader"')
        self.assertContains(reader_response, 'data-reader-status')
        self.assertContains(reader_response, 'fetch(root.dataset.readerUrl')
        self.assertContains(reader_response, 'Your sign-in session expired.')
        self.assertNotContains(reader_response, '<iframe')
        self.assertNotContains(reader_response, 'Read pages 1-2 (Pages 1-2)')
        reader_file_response = self.client.get(
            reverse('pod_book_read_file', args=[self.pod.pk, book.pk]),
            secure=True,
        )
        try:
            self.assertEqual(reader_file_response.status_code, 200)
            self.assertEqual(reader_file_response['Content-Type'], 'application/pdf')
        finally:
            reader_file_response.close()
        progress_response = self.client.post(
            reverse(
                'pod_book_section_progress',
                args=[self.pod.pk, book.pk, sections[0].pk],
            ),
            {'mark_complete': '1'},
            secure=True,
        )
        self.assertEqual(progress_response.status_code, 302)
        self.assertTrue(
            PodBookSectionProgress.objects.filter(
                section=sections[0],
                user=self.member,
            ).exists()
        )

    def test_missing_generated_reader_pdf_is_rebuilt_from_original_book(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        book = PodBook.objects.create(
            pod=self.pod,
            title='A Converted Book',
            document=SimpleUploadedFile('converted-book.docx', b'word-document'),
            duration_weeks=4,
            assigned_by=self.leader,
        )
        self.client.force_login(self.member)
        with patch('pods.books.convert_word_document', return_value=(make_pdf(4), None)):
            first_response = self.client.get(
                reverse('pod_book_read', args=[self.pod.pk, book.pk]),
                secure=True,
            )
            self.assertEqual(first_response.status_code, 200)
            book.refresh_from_db()
            old_reader_name = book.reader_pdf.name
            self.assertTrue(book.reader_pdf.storage.exists(old_reader_name))

            book.reader_pdf.storage.delete(old_reader_name)
            second_response = self.client.get(
                reverse('pod_book_read', args=[self.pod.pk, book.pk]),
                secure=True,
            )

        self.assertEqual(second_response.status_code, 200)
        book.refresh_from_db()
        self.assertNotEqual(book.reader_pdf.name, old_reader_name)
        self.assertTrue(book.reader_pdf.storage.exists(book.reader_pdf.name))

    def test_pod_leader_can_delete_their_book_and_its_reading_data(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        book = PodBook.objects.create(
            pod=self.pod,
            title='Book to delete',
            document=SimpleUploadedFile('book-to-delete.pdf', b'%PDF-original'),
            assigned_by=self.leader,
        )
        book.reader_pdf.save(
            'reader-copy.pdf',
            SimpleUploadedFile('reader-copy.pdf', b'%PDF-reader'),
            save=True,
        )
        original_path = Path(book.document.path)
        reader_path = Path(book.reader_pdf.path)
        section = PodBookSection.objects.create(
            book=book,
            week_number=1,
            title='Pages 1-1',
            start_page=1,
            end_page=1,
        )
        PodBookSectionProgress.objects.create(section=section, user=self.member)
        review = PodBookReview.objects.create(
            book=book,
            user=self.member,
            week_number=1,
            review='A review to remove with this assignment.',
        )
        PodBookReviewComment.objects.create(
            review=review,
            author=self.member,
            body='A comment to remove with the review.',
        )
        self.client.force_login(self.leader)
        detail_response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )
        delete_url = reverse('pod_book_delete', args=[self.pod.pk, book.pk])
        confirmation_response = self.client.post(delete_url, secure=True)

        self.assertContains(detail_response, 'Delete my book')
        self.assertEqual(confirmation_response.status_code, 200)
        self.assertContains(confirmation_response, 'Book to delete')
        self.assertTrue(PodBook.objects.filter(pk=book.pk).exists())

        delete_response = self.client.post(
            delete_url,
            {'confirm_action': 'yes'},
            secure=True,
        )

        self.assertRedirects(
            delete_response,
            reverse('pod_detail', args=[self.pod.pk]),
            fetch_redirect_response=False,
        )
        self.assertFalse(PodBook.objects.filter(pk=book.pk).exists())
        self.assertFalse(PodBookSection.objects.filter(pk=section.pk).exists())
        self.assertFalse(PodBookSectionProgress.objects.filter(section=section).exists())
        self.assertFalse(PodBookReview.objects.filter(pk=review.pk).exists())
        self.assertFalse(PodBookReviewComment.objects.filter(review=review).exists())
        self.assertFalse(original_path.exists())
        self.assertFalse(reader_path.exists())

    def test_only_the_uploader_who_leads_the_pod_can_delete_the_book(self):
        book = PodBook.objects.create(
            pod=self.pod,
            title='Another leader uploaded this',
            document='pods/books/another-leader.pdf',
            assigned_by=self.leader,
        )
        replacement_leader = CustomUser.objects.create_user(
            username='replacement-pod-leader',
            password='test-password',
            role='mentor',
        )
        self.pod.leader = replacement_leader
        self.pod.save(update_fields=['leader'])
        self.client.force_login(replacement_leader)

        response = self.client.post(
            reverse('pod_book_delete', args=[self.pod.pk, book.pk]),
            {'confirm_action': 'yes'},
            secure=True,
        )

        self.assertEqual(response.status_code, 403)
        self.assertTrue(PodBook.objects.filter(pk=book.pk).exists())

    def test_reader_endpoint_reports_a_missing_original_file(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        book = PodBook.objects.create(
            pod=self.pod,
            title='A Missing Book',
            document=SimpleUploadedFile(
                'missing-book.pdf',
                make_pdf(1),
                content_type='application/pdf',
            ),
            duration_weeks=1,
            assigned_by=self.leader,
        )
        book.reader_pdf.name = book.document.name
        book.save(update_fields=['reader_pdf'])
        book.document.storage.delete(book.document.name)
        self.client.force_login(self.member)

        response = self.client.get(
            reverse('pod_book_read_file', args=[self.pod.pk, book.pk]),
            secure=True,
        )

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, 'missing from storage', status_code=404)

    def test_reader_file_slices_week_supports_etag_304_and_byte_ranges(self):
        media_directory = tempfile.TemporaryDirectory()
        cache_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        self.addCleanup(cache_directory.cleanup)
        settings_override = override_settings(
            MEDIA_ROOT=media_directory.name,
            POD_BOOK_CACHE_DIR=cache_directory.name,
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)

        book = PodBook.objects.create(
            pod=self.pod,
            title='A Twelve Page Book',
            document=SimpleUploadedFile(
                'twelve-page-book.pdf',
                make_pdf(12),
                content_type='application/pdf',
            ),
            duration_weeks=4,
            assigned_by=self.leader,
        )
        book.reader_pdf.name = book.document.name
        book.save(update_fields=['reader_pdf'])

        self.client.force_login(self.member)
        reader_page = self.client.get(
            reverse('pod_book_read', args=[self.pod.pk, book.pk]),
            secure=True,
        )
        self.assertEqual(reader_page.status_code, 200)
        self.assertContains(reader_page, 'data-total-pages="12"')
        self.assertContains(reader_page, '?week=1')

        file_url = f"{reverse('pod_book_read_file', args=[self.pod.pk, book.pk])}?week=1"
        sliced_response = self.client.get(file_url, secure=True)
        try:
            self.assertEqual(sliced_response.status_code, 200)
            self.assertEqual(sliced_response['Content-Type'], 'application/pdf')
            self.assertEqual(sliced_response['X-Book-Section-Sliced'], '1')
            self.assertEqual(sliced_response['Accept-Ranges'], 'bytes')
            self.assertIn('max-age=86400', sliced_response['Cache-Control'])
            etag = sliced_response['ETag']
            self.assertTrue(etag)
            sliced_bytes = b''.join(sliced_response.streaming_content)
        finally:
            sliced_response.close()

        self.assertEqual(len(PdfReader(BytesIO(sliced_bytes)).pages), 3)

        not_modified = self.client.get(
            file_url,
            HTTP_IF_NONE_MATCH=etag,
            secure=True,
        )
        self.assertEqual(not_modified.status_code, 304)
        self.assertEqual(not_modified['ETag'], etag)

        range_response = self.client.get(
            file_url,
            HTTP_RANGE='bytes=0-19',
            secure=True,
        )
        self.assertEqual(range_response.status_code, 206)
        self.assertEqual(
            range_response['Content-Range'],
            f'bytes 0-19/{len(sliced_bytes)}',
        )
        self.assertEqual(range_response.content, sliced_bytes[:20])

    def test_weekly_reviews_are_unique_editable_and_cannot_be_submitted_early(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        book = PodBook.objects.create(
            pod=self.pod,
            title='A Book for the Pod',
            document=SimpleUploadedFile('pod-book.docx', b'word-document'),
            duration_weeks=3,
            assigned_by=self.leader,
        )
        self.client.force_login(self.member)

        first_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'submit_book_review': '1',
                'week_number': '1',
                'review': 'My first thoughts.',
            },
            secure=True,
        )
        update_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'submit_book_review': '1',
                'week_number': '1',
                'review': 'My updated first-week thoughts.',
            },
            secure=True,
        )
        early_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'submit_book_review': '1',
                'week_number': '2',
                'review': 'This week has not started yet.',
            },
            secure=True,
        )

        self.assertEqual(first_response.status_code, 302)
        self.assertEqual(update_response.status_code, 302)
        self.assertEqual(early_response.status_code, 200)
        review = PodBookReview.objects.get(book=book, user=self.member, week_number=1)
        self.assertEqual(review.review, 'My updated first-week thoughts.')
        self.assertEqual(PodBookReview.objects.filter(book=book, user=self.member).count(), 1)

    def test_pod_members_can_track_lagging_reviews_and_reply_to_review_threads(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        lagging_member = CustomUser.objects.create_user(
            username='pod-lagging-member',
            password='test-password',
        )
        PodMember.objects.create(pod=self.pod, user=lagging_member, role='MEMBER')
        book = PodBook.objects.create(
            pod=self.pod,
            title='A Book for the Pod',
            document=SimpleUploadedFile('pod-book.pdf', b'%PDF-book-content'),
            duration_weeks=3,
            started_on=timezone.localdate() - timedelta(days=8),
            assigned_by=self.leader,
        )
        review = PodBookReview.objects.create(
            book=book,
            user=self.member,
            week_number=1,
            review='This chapter helped me understand the topic.',
        )
        comment_url = reverse(
            'pod_book_review_comment',
            args=[self.pod.pk, book.pk, review.pk],
        )
        self.client.force_login(self.member)
        comment_response = self.client.post(
            comment_url,
            {'body': 'Thanks for sharing this.'},
            secure=True,
        )
        comment = PodBookReviewComment.objects.get(review=review)

        self.client.force_login(self.leader)
        reply_response = self.client.post(
            comment_url,
            {'body': 'Glad it was helpful.', 'parent_id': str(comment.pk)},
            secure=True,
        )
        self.assertEqual(comment_response.status_code, 302)
        self.assertEqual(reply_response.status_code, 302)
        self.assertTrue(PodBookReviewComment.objects.filter(parent=comment).exists())

        self.client.force_login(lagging_member)
        detail_response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )
        week_progress = {
            entry['user'].username: entry['review_status']
            for entry in detail_response.context['book_weeks'][0]['member_progress']
        }
        self.assertEqual(week_progress['pod-member'], 'reviewed')
        self.assertEqual(week_progress['pod-lagging-member'], 'behind')
        self.assertContains(detail_response, 'This chapter helped me understand the topic.')
        self.assertContains(detail_response, 'Thanks for sharing this.')
        self.assertContains(detail_response, 'Glad it was helpful.')

    def test_oversight_mentor_cannot_comment_on_book_reviews(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        book = PodBook.objects.create(
            pod=self.pod,
            title='A Book for the Pod',
            document=SimpleUploadedFile('pod-book.pdf', b'%PDF-book-content'),
            assigned_by=self.leader,
        )
        review = PodBookReview.objects.create(
            book=book,
            user=self.member,
            week_number=1,
            review='A weekly review.',
        )
        mentor = CustomUser.objects.create_user(
            username='pod-oversight-reader',
            password='test-password',
        )
        ApprenticeOversight.objects.create(mentor=mentor, apprentice_pod=self.pod)
        self.client.force_login(mentor)

        response = self.client.post(
            reverse('pod_book_review_comment', args=[self.pod.pk, book.pk, review.pk]),
            {'body': 'This should remain read-only.'},
            secure=True,
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(PodBookReviewComment.objects.exists())

    def test_only_pod_participants_can_download_book(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        book = PodBook.objects.create(
            pod=self.pod,
            title='A Book for the Pod',
            document=SimpleUploadedFile('pod-book.pdf', b'%PDF-book-content'),
            assigned_by=self.leader,
        )
        outsider = CustomUser.objects.create_user(
            username='pod-book-outsider',
            password='test-password',
        )
        url = reverse('pod_book_file', args=[self.pod.pk, book.pk])

        self.client.force_login(self.member)
        allowed_response = self.client.get(url, secure=True)
        self.assertEqual(allowed_response.status_code, 200)
        self.assertEqual(b''.join(allowed_response.streaming_content), b'%PDF-book-content')

        self.client.force_login(outsider)
        denied_response = self.client.get(url, secure=True)
        self.assertEqual(denied_response.status_code, 403)

    def test_apprentice_oversight_is_read_only_for_chat(self):
        mentor = CustomUser.objects.create_user(
            username='oversight-mentor',
            password='test-password',
        )
        ApprenticeOversight.objects.create(mentor=mentor, apprentice_pod=self.pod)
        self.client.force_login(mentor)

        response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'send_message': '1', 'body': 'This should not be posted.'},
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(PodMessage.objects.filter(pod=self.pod).exists())

    def test_pod_leader_can_rotate_code_and_user_can_join_with_it(self):
        old_code = self.pod.join_code
        self.client.force_login(self.leader)

        detail_response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )
        rotate_response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'rotate_join_code': '1'},
            secure=True,
        )
        self.pod.refresh_from_db()

        self.assertContains(detail_response, old_code)
        self.assertEqual(rotate_response.status_code, 302)
        self.assertNotEqual(self.pod.join_code, old_code)

        joiner = CustomUser.objects.create_user(
            username='pod-code-joiner',
            password='test-password',
        )
        self.client.force_login(joiner)
        join_response = self.client.post(
            reverse('pod_join'),
            {'code': self.pod.join_code},
            secure=True,
        )

        self.assertRedirects(
            join_response,
            reverse('pod_detail', args=[self.pod.pk]),
            fetch_redirect_response=False,
        )
        self.assertTrue(
            PodMember.objects.filter(pod=self.pod, user=joiner, role='MEMBER').exists()
        )

    def test_non_manager_cannot_rotate_pod_join_code(self):
        join_code = self.pod.join_code
        self.client.force_login(self.member)

        response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {'rotate_join_code': '1'},
            secure=True,
        )

        self.assertEqual(response.status_code, 403)
        self.pod.refresh_from_db()
        self.assertEqual(self.pod.join_code, join_code)

    def test_only_admin_can_delete_pod_and_related_data(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        settings_override = override_settings(MEDIA_ROOT=media_directory.name)
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        course = Course.objects.create(title='Pod course', pod=self.pod)
        module = Module.objects.create(course=course, title='Pod module')
        lesson = Lesson.objects.create(
            title='Pod lesson',
            content='Lesson content.',
            module=module,
            created_by=self.leader,
        )
        lesson.audio_file.save(
            'pod-lesson.mp3',
            SimpleUploadedFile('pod-lesson.mp3', b'audio-content', content_type='audio/mpeg'),
        )
        audio_path = Path(lesson.audio_file.path)
        book = PodBook.objects.create(
            pod=self.pod,
            title='Pod book',
            document=SimpleUploadedFile('pod-book.pdf', b'%PDF-book-content'),
            assigned_by=self.leader,
        )
        book_path = Path(book.document.path)
        PodMessage.objects.create(pod=self.pod, author=self.member, body='Pod message')
        admin = CustomUser.objects.create_user(
            username='pod-delete-admin',
            password='test-password',
            is_staff=True,
        )

        self.client.force_login(self.leader)
        denied_response = self.client.post(
            reverse('pod_delete', args=[self.pod.pk]),
            secure=True,
        )
        self.assertEqual(denied_response.status_code, 403)
        self.assertTrue(Pod.objects.filter(pk=self.pod.pk).exists())

        self.client.force_login(admin)
        detail_response = self.client.get(
            reverse('pod_detail', args=[self.pod.pk]),
            secure=True,
        )
        delete_response = self.client.post(
            reverse('pod_delete', args=[self.pod.pk]),
            {'confirm_action': 'yes'},
            secure=True,
        )

        self.assertContains(detail_response, 'Delete Pod permanently')
        self.assertContains(detail_response, 'data-confirm-delete')
        self.assertRedirects(
            delete_response,
            reverse('pod_list'),
            fetch_redirect_response=False,
        )
        self.assertFalse(Pod.objects.filter(pk=self.pod.pk).exists())
        self.assertFalse(Course.objects.filter(pk=course.pk).exists())
        self.assertFalse(Lesson.objects.filter(pk=lesson.pk).exists())
        self.assertFalse(audio_path.exists())
        self.assertFalse(book_path.exists())


class PodCommunityTests(TestCase):
    def setUp(self):
        self.leader = CustomUser.objects.create_user(
            username='community-leader',
            password='test-password',
        )
        self.member = CustomUser.objects.create_user(
            username='community-member',
            password='test-password',
        )
        self.other_member = CustomUser.objects.create_user(
            username='community-other-member',
            password='test-password',
        )
        self.pod = Pod.objects.create(
            name='Community Pod',
            leader=self.leader,
            learning_space_enabled=True,
            meetings_enabled=True,
        )
        PodMember.objects.create(pod=self.pod, user=self.leader, role='LEADER')
        PodMember.objects.create(pod=self.pod, user=self.member, role='MEMBER')
        PodMember.objects.create(pod=self.pod, user=self.other_member, role='MEMBER')

    def test_private_prayer_requests_and_weekly_goals_respect_visibility(self):
        week_start = timezone.localdate()
        week_start -= timedelta(days=week_start.weekday())
        self.client.force_login(self.member)

        prayer_response = self.client.post(
            reverse('pod_community', args=[self.pod.pk]),
            {
                'add_prayer_request': '1',
                'title': 'Private prayer',
                'body': 'A personal request.',
                'visibility': 'leader',
            },
            secure=True,
        )
        goal_response = self.client.post(
            reverse('pod_community', args=[self.pod.pk]),
            {
                'save_weekly_goal': '1',
                'week_start': week_start.isoformat(),
                'goal': 'Read and reflect daily.',
                'reflection': 'I am getting started.',
            },
            secure=True,
        )

        self.assertEqual(prayer_response.status_code, 302)
        self.assertEqual(goal_response.status_code, 302)
        self.client.force_login(self.other_member)
        peer_response = self.client.get(
            reverse('pod_community', args=[self.pod.pk]),
            secure=True,
        )
        self.assertNotContains(peer_response, 'A personal request.')
        self.assertNotContains(peer_response, 'Read and reflect daily.')

        self.client.force_login(self.leader)
        leader_response = self.client.get(
            reverse('pod_community', args=[self.pod.pk]),
            secure=True,
        )
        self.assertContains(leader_response, 'A personal request.')
        self.assertContains(leader_response, 'Read and reflect daily.')
        self.assertEqual(PodPrayerRequest.objects.get().visibility, 'leader')
        self.assertEqual(PodWeeklyGoal.objects.get().user, self.member)

    def test_leader_can_publish_announcement_and_resource(self):
        self.client.force_login(self.leader)

        announcement_response = self.client.post(
            reverse('pod_community', args=[self.pod.pk]),
            {
                'publish_announcement': '1',
                'title': 'This week',
                'body': 'We meet on Friday.',
            },
            secure=True,
        )
        resource_response = self.client.post(
            reverse('pod_community', args=[self.pod.pk]),
            {
                'add_resource': '1',
                'title': 'Study notes',
                'resource_type': 'note',
                'notes': 'Read the assigned passage.',
            },
            secure=True,
        )

        self.assertEqual(announcement_response.status_code, 302)
        self.assertEqual(resource_response.status_code, 302)
        self.assertEqual(PodAnnouncement.objects.count(), 1)
        self.assertEqual(PodResource.objects.count(), 1)

        self.client.force_login(self.member)
        member_response = self.client.get(
            reverse('pod_community', args=[self.pod.pk]),
            secure=True,
        )
        self.assertContains(member_response, 'We meet on Friday.')
        self.assertContains(member_response, 'Read the assigned passage.')
        denied_response = self.client.post(
            reverse('pod_community', args=[self.pod.pk]),
            {
                'publish_announcement': '1',
                'title': 'Unauthorized',
                'body': 'Members cannot publish announcements.',
            },
            secure=True,
        )
        self.assertEqual(denied_response.status_code, 403)
        self.assertEqual(PodAnnouncement.objects.count(), 1)

    def test_leader_records_attendance_and_members_can_comment(self):
        meeting = PodMeeting.objects.create(
            pod=self.pod,
            created_by=self.leader,
            title='Weekly gathering',
            scheduled_at=timezone.now() + timedelta(days=2),
        )
        self.client.force_login(self.leader)
        attendance_response = self.client.post(
            reverse('pod_meeting_detail', args=[self.pod.pk, meeting.pk]),
            {
                'save_attendance': '1',
                'present_members': [str(self.member.pk)],
            },
            secure=True,
        )
        self.assertEqual(attendance_response.status_code, 302)
        self.assertTrue(PodMeetingAttendance.objects.get(
            meeting=meeting,
            user=self.member,
        ).attended)

        self.client.force_login(self.member)
        comment_response = self.client.post(
            reverse('pod_meeting_detail', args=[self.pod.pk, meeting.pk]),
            {
                'add_meeting_comment': '1',
                'body': 'I will bring the notes.',
            },
            secure=True,
        )
        self.assertEqual(comment_response.status_code, 302)
        self.assertEqual(PodMeetingComment.objects.get().author, self.member)
        detail_response = self.client.get(
            reverse('pod_meeting_detail', args=[self.pod.pk, meeting.pk]),
            secure=True,
        )
        self.assertContains(detail_response, 'Present')
        self.assertContains(detail_response, 'I will bring the notes.')

    def test_notification_preferences_can_be_saved_per_pod(self):
        self.client.force_login(self.member)

        response = self.client.post(
            reverse('pod_detail', args=[self.pod.pk]),
            {
                'save_notification_preferences': '1',
                'meeting_reminders_enabled': 'on',
                'lesson_notifications_enabled': 'on',
            },
            secure=True,
        )

        self.assertEqual(response.status_code, 302)
        membership = PodMember.objects.get(pod=self.pod, user=self.member)
        self.assertTrue(membership.meeting_reminders_enabled)
        self.assertTrue(membership.lesson_notifications_enabled)
        self.assertFalse(membership.checkin_reminders_enabled)
        self.assertFalse(membership.announcement_notifications_enabled)
        self.assertFalse(membership.discussion_notifications_enabled)

    def test_reminder_command_sends_each_due_reminder_once(self):
        self.pod.daily_checkins_enabled = True
        self.pod.save(update_fields=['daily_checkins_enabled'])
        now = timezone.now().astimezone(datetime_timezone.utc).replace(
            hour=20,
            minute=15,
            second=0,
            microsecond=0,
        )
        PodDailyCheckIn.objects.create(
            pod=self.pod,
            user=self.member,
            date=now.date(),
            devotional_notes='Already checked in.',
        )
        meeting = PodMeeting.objects.create(
            pod=self.pod,
            created_by=self.leader,
            title='Tomorrow gathering',
            scheduled_at=now + timedelta(hours=3),
        )

        with patch(
            'pods.management.commands.send_pod_reminders.timezone.now',
            return_value=now,
        ):
            call_command('send_pod_reminders', stdout=StringIO())
            call_command('send_pod_reminders', stdout=StringIO())

        self.assertEqual(PodReminderDelivery.objects.count(), 5)
        self.assertEqual(Notification.objects.filter(user=self.member).count(), 1)
        self.assertEqual(
            Notification.objects.filter(
                user=self.member,
                related_url=f'/pods/{self.pod.pk}/meetings/{meeting.pk}/',
            ).count(),
            1,
        )

    def test_pod_meeting_link_normalization_instant_link_and_editing(self):
        self.client.force_login(self.leader)
        pod_url = reverse('pod_detail', args=[self.pod.pk])

        schedule_page = self.client.get(pod_url, secure=True)
        self.assertContains(schedule_page, 'type="text" name="meeting_url"')

        # Schedule without https:// prefix -> auto-normalized and notifies member
        create_res = self.client.post(
            pod_url,
            {
                'schedule_meeting': '1',
                'title': 'Leadership Sync',
                'details': 'Conference call check.',
                'scheduled_at': '2027-05-01T18:00',
                'meeting_url': 'zoom.us/j/11223344',
            },
            secure=True,
        )
        self.assertRedirects(create_res, pod_url, fetch_redirect_response=False)
        meeting = PodMeeting.objects.get(pod=self.pod, title='Leadership Sync')
        self.assertEqual(meeting.meeting_url, 'https://zoom.us/j/11223344')
        self.assertTrue(
            Notification.objects.filter(
                user=self.member,
                title__contains='Leadership Sync',
            ).exists()
        )

        # Edit meeting on meeting_detail to generate an instant Jitsi room
        meeting_url = reverse('pod_meeting_detail', args=[self.pod.pk, meeting.pk])
        edit_res = self.client.post(
            meeting_url,
            {
                'update_meeting': '1',
                'title': 'Leadership Sync Updated',
                'details': 'Updated link.',
                'scheduled_at': '2027-05-01T18:30',
                'meeting_url': '',
                'generate_instant_link': 'on',
            },
            secure=True,
        )
        self.assertRedirects(edit_res, meeting_url, fetch_redirect_response=False)
        meeting.refresh_from_db()
        self.assertEqual(meeting.title, 'Leadership Sync Updated')
        self.assertTrue(meeting.meeting_url.startswith('https://meet.jit.si/camp-of-gilgal-'))

    def test_pod_announcement_supports_conference_call_link(self):
        self.client.force_login(self.leader)
        community_url = reverse('pod_community', args=[self.pod.pk])
        response = self.client.post(
            community_url,
            {
                'publish_announcement': '1',
                'title': 'Tonight Prayer Conference',
                'body': 'Join us on the call at 8 PM.',
                'call_url': 'meet.google.com/xyz-1234-abc',
                'is_pinned': 'on',
            },
            secure=True,
        )
        self.assertRedirects(response, community_url, fetch_redirect_response=False)
        page = self.client.get(community_url, secure=True)
        self.assertContains(page, 'https://meet.google.com/xyz-1234-abc')
        self.assertContains(page, 'Join conference call')
