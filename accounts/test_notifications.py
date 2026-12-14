from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import CustomUser, Mentorship, Notification, PlatformConference
from accounts.utils import (
    build_discipleship_tree,
    get_multiplication_stats,
    normalize_call_url,
    notify_user,
)
from curriculum.models import Lesson
from growth.models import Assignment, Reflection
from pods.models import Pod


class NotificationFlowTests(TestCase):
    def test_notify_user_creates_unread_notification(self):
        user = CustomUser.objects.create_user(username='demo-user', email='demo@example.com', password='Pass1234!')

        notify_user(user, 'Welcome', 'You are now a Multiply member.', '/profile/')

        notification = user.notifications.get()
        self.assertEqual(notification.title, 'Welcome')
        self.assertFalse(notification.is_read)

    def test_mark_read_requires_post_and_does_not_navigate_away(self):
        user = CustomUser.objects.create_user(username='notification-user', password='Pass1234!')
        notification = notify_user(
            user,
            'New activity',
            'There is a new update.',
            '/questions/',
        )
        self.client.force_login(user)
        url = reverse('notification_read', args=[notification.pk])

        get_response = self.client.get(url, secure=True)
        self.assertEqual(get_response.status_code, 405)
        notification.refresh_from_db()
        self.assertFalse(notification.is_read)

        post_response = self.client.post(url, secure=True)
        self.assertRedirects(
            post_response,
            reverse('notifications'),
            fetch_redirect_response=False,
        )
        notification.refresh_from_db()
        self.assertTrue(notification.is_read)

    def test_seed_demo_data_creates_demo_records(self):
        call_command('seed_demo_data')

        self.assertTrue(CustomUser.objects.filter(username='campadmin').exists())
        self.assertTrue(CustomUser.objects.filter(username='mentorone').exists())
        self.assertTrue(CustomUser.objects.filter(username='menteeone').exists())
        self.assertTrue(Pod.objects.filter(name='Faith Walk Pod').exists())
        self.assertTrue(Lesson.objects.filter(title='Foundations of Prayer').exists())
        self.assertTrue(Assignment.objects.filter(title='Pray daily with a partner').exists())

    def test_build_discipleship_tree_uses_mentorship_relationships(self):
        mentor = CustomUser.objects.create_user(username='mentor', email='mentor@example.com', password='Pass1234!')
        mentee = CustomUser.objects.create_user(username='mentee', email='mentee@example.com', password='Pass1234!')
        Mentorship.objects.create(mentor=mentor, mentee=mentee)

        assignment = Assignment.objects.create(
            title='Test challenge',
            instruction='Do the test',
            created_by=mentor,
        )
        Reflection.objects.create(
            assignment=assignment,
            user=mentee,
            written_content='I learned something.',
            is_approved=True,
            status='approved',
        )

        tree = build_discipleship_tree(mentor)
        stats = get_multiplication_stats(mentor)

        self.assertEqual(len(tree), 1)
        self.assertEqual(tree[0]['generation'], 1)
        self.assertEqual(tree[0]['completed_challenges'], 1)
        self.assertEqual(stats['gen_1_count'], 1)
        self.assertEqual(stats['total_footprint'], 1)


class PlatformConferenceTests(TestCase):
    def setUp(self):
        self.admin = CustomUser.objects.create_user(
            username='conf-admin',
            email='conf-admin@example.com',
            password='Pass1234!',
            role='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.member = CustomUser.objects.create_user(
            username='conf-member',
            email='conf-member@example.com',
            password='Pass1234!',
            role='mentee',
        )

    def test_call_url_normalization_handles_missing_and_partial_schemes(self):
        examples = {
            'meet.google.com/abc-defg-hij': 'https://meet.google.com/abc-defg-hij',
            '//meet.google.com/abc-defg-hij': 'https://meet.google.com/abc-defg-hij',
            'HTTP:meet.google.com/abc-defg-hij': 'http://meet.google.com/abc-defg-hij',
            'https://meet.google.com/abc-defg-hij': 'https://meet.google.com/abc-defg-hij',
        }

        for pasted_url, expected_url in examples.items():
            with self.subTest(pasted_url=pasted_url):
                self.assertEqual(normalize_call_url(pasted_url), expected_url)

    def test_non_admin_cannot_create_platform_conference(self):
        self.client.force_login(self.member)
        response = self.client.get(reverse('conference_create'), secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response['Location'])

    def test_admin_can_announce_conference_with_scheme_less_link_and_notify_users(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('conference_create'),
            {
                'title': 'Annual Gilgal Conference',
                'summary': 'All disciples are invited to join.',
                'scheduled_at': '2027-03-10T17:00',
                'call_url': 'meet.google.com/abc-defg-hij',
                'is_active': 'on',
                'notify_all_users': 'on',
            },
            secure=True,
        )

        self.assertRedirects(response, reverse('conference_list'), fetch_redirect_response=False)
        conference = PlatformConference.objects.get(title='Annual Gilgal Conference')
        self.assertEqual(conference.call_url, 'https://meet.google.com/abc-defg-hij')
        self.assertTrue(conference.is_active)

        # Active banner should appear on the landing page and conferences page
        landing_res = self.client.get(reverse('landing'), secure=True)
        self.assertContains(landing_res, 'Annual Gilgal Conference')
        self.assertContains(landing_res, 'https://meet.google.com/abc-defg-hij')

        # Active member received an in-app notification pointing to conferences
        self.assertTrue(
            Notification.objects.filter(
                user=self.member,
                title__contains='Annual Gilgal Conference',
                related_url=reverse('conference_list'),
            ).exists()
        )

    def test_admin_can_announce_conference_with_http_link(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('conference_create'),
            {
                'title': 'HTTP Conference',
                'summary': 'Conference link accepts an explicit HTTP scheme.',
                'scheduled_at': '2027-03-10T17:00',
                'call_url': 'http://meet.google.com/abc-defg-hij',
            },
            secure=True,
        )

        self.assertRedirects(response, reverse('conference_list'), fetch_redirect_response=False)
        conference = PlatformConference.objects.get(title='HTTP Conference')
        self.assertEqual(conference.call_url, 'http://meet.google.com/abc-defg-hij')

    def test_admin_can_generate_instant_conference_link_and_update_existing(self):
        self.client.force_login(self.admin)
        create_res = self.client.post(
            reverse('conference_create'),
            {
                'title': 'Prayer Summit',
                'summary': 'Instant link test.',
                'scheduled_at': '2027-04-01T19:00',
                'call_url': '',
                'generate_instant_link': 'on',
                'is_active': 'on',
            },
            secure=True,
        )
        self.assertEqual(create_res.status_code, 302)
        conference = PlatformConference.objects.get(title='Prayer Summit')
        self.assertTrue(conference.call_url.startswith('https://meet.jit.si/camp-of-gilgal-'))

        # Edit the call link later
        edit_res = self.client.post(
            reverse('conference_edit', args=[conference.pk]),
            {
                'title': 'Prayer Summit Updated',
                'summary': 'Updated link.',
                'scheduled_at': '2027-04-01T19:30',
                'call_url': 'zoom.us/j/987654321',
                'is_active': 'on',
                'notify_all_users': 'on',
            },
            secure=True,
        )
        self.assertRedirects(edit_res, reverse('conference_list'), fetch_redirect_response=False)
        conference.refresh_from_db()
        self.assertEqual(conference.title, 'Prayer Summit Updated')
        self.assertEqual(conference.call_url, 'https://zoom.us/j/987654321')
        self.assertTrue(
            Notification.objects.filter(
                user=self.member,
                title__contains='Conference call link updated',
            ).exists()
        )
