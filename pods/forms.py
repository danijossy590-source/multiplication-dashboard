from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone
from accounts.forms import NormalizedURLField
from accounts.utils import generate_conference_room_url
from .models import Pod, PodMember

User = get_user_model()

POD_FEATURE_FIELD_NAMES = (
    'group_chat_enabled',
    'private_chat_enabled',
    'meetings_enabled',
    'book_club_enabled',
    'daily_checkins_enabled',
    'learning_space_enabled',
)


class PodForm(forms.ModelForm):
    '''this creates the Pod form'''
    class Meta:
        model = Pod
        fields = ['name', 'description', *POD_FEATURE_FIELD_NAMES]

    def __init__(self, *args, **kwargs):
        is_admin = kwargs.pop('is_admin', False)
        initial = kwargs.get('initial') or {}
        kwargs['initial'] = {
            **{field_name: False for field_name in POD_FEATURE_FIELD_NAMES},
            **initial,
        }
        super().__init__(*args, **kwargs)
        if is_admin:
            active_users = User.objects.filter(is_active=True).order_by('username')
            self.fields['leader'] = forms.ModelChoiceField(
                queryset=active_users,
                help_text="Choose the primary leader for this Pod.",
            )
            self.fields['mentors'] = forms.ModelMultipleChoiceField(
                queryset=active_users,
                required=False,
                widget=forms.CheckboxSelectMultiple,
                help_text="Optionally assign mentors who can participate in this Pod.",
            )


class PodFeatureSettingsForm(forms.ModelForm):
    class Meta:
        model = Pod
        fields = [
            'group_chat_enabled',
            'private_chat_enabled',
            'meetings_enabled',
            'book_club_enabled',
            'learning_space_enabled',
        ]


class AddMemberForm(forms.Form):
    """Form to add an existing registered user to a Pod. """
    username = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'w-full p-2 border rounded', 'placeholder': 'Enter Disciple username'})
    )
    

    role = forms.ChoiceField(
        choices=[choice for choice in PodMember.ROLE_CHOICES if choice[0] != 'LEADER'],
        widget=forms.Select(attrs={'class': 'w-full p-2 border rounded'})
    )


class JoinPodForm(forms.Form):
    code = forms.CharField(
        max_length=24,
        strip=True,
        widget=forms.TextInput(attrs={
            'autocomplete': 'off',
            'placeholder': 'Enter the Pod access code',
            'class': 'w-full rounded-lg border p-2.5',
        }),
    )


class AssignMentorsForm(forms.Form):
    mentors = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Selected mentors can view and participate in this Pod.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['mentors'].queryset = User.objects.filter(is_active=True).order_by('username')


class PodMessageForm(forms.Form):
    body = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={
            'class': 'w-full p-3 border rounded-lg',
            'rows': 2,
            'placeholder': 'Write a message to your Pod...',
        }),
    )


class PodPrivateMessageForm(forms.Form):
    body = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={
            'class': 'w-full rounded-lg border p-3',
            'rows': 3,
            'placeholder': 'Write a private message to your Pod leader...',
        }),
    )


class PodDailyCheckInForm(forms.Form):
    date = forms.DateField(
        widget=forms.DateInput(attrs={
            'type': 'date',
            'class': 'rounded-lg border border-gray-300 p-2.5',
        }),
    )
    prayer_hours = forms.IntegerField(
        min_value=0,
        max_value=24,
        required=False,
        initial=0,
        label='Prayer hours',
    )
    prayer_minutes = forms.IntegerField(
        min_value=0,
        max_value=59,
        required=False,
        initial=0,
        label='Additional prayer minutes',
    )
    devotional_notes = forms.CharField(
        max_length=5000,
        required=False,
        widget=forms.Textarea(attrs={
            'rows': 4,
            'placeholder': 'Share your devotional reading or study notes for this day...',
        }),
    )

    def clean(self):
        cleaned_data = super().clean()
        prayer_hours = cleaned_data.get('prayer_hours')
        prayer_minutes = cleaned_data.get('prayer_minutes')
        devotional_notes = cleaned_data.get('devotional_notes', '').strip()
        checkin_date = cleaned_data.get('date')

        if prayer_hours is not None and prayer_minutes is not None:
            if prayer_hours == 24 and prayer_minutes:
                self.add_error('prayer_minutes', 'Prayer time cannot exceed 24 hours.')
        if checkin_date and checkin_date > timezone.localdate():
            self.add_error('date', 'You cannot submit a check-in for a future date.')
        if (
            prayer_hours in (None, 0)
            and prayer_minutes in (None, 0)
            and not devotional_notes
        ):
            raise forms.ValidationError(
                'Enter your prayer time or devotional notes before saving.'
            )
        return cleaned_data


class PodAnnouncementForm(forms.Form):
    title = forms.CharField(max_length=200)
    body = forms.CharField(
        max_length=5000,
        widget=forms.Textarea(attrs={'rows': 4}),
    )
    call_url = NormalizedURLField(
        max_length=500,
        required=False,
        label='Conference / call link (optional)',
        widget=forms.TextInput(attrs={'placeholder': 'https://meet.google.com/... or zoom.us/j/...'}),
    )
    is_pinned = forms.BooleanField(required=False)


class PodPrayerRequestForm(forms.Form):
    title = forms.CharField(max_length=200)
    body = forms.CharField(
        max_length=3000,
        widget=forms.Textarea(attrs={
            'rows': 4,
            'placeholder': 'Share only what you are comfortable sharing.',
        }),
    )
    visibility = forms.ChoiceField(
        choices=[
            ('pod', 'Share with the whole Pod'),
            ('leader', 'Only me and the Pod leader'),
        ],
        initial='pod',
    )


class PodWeeklyGoalForm(forms.Form):
    week_start = forms.DateField(
        widget=forms.DateInput(attrs={'type': 'date'}),
    )
    goal = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={'rows': 3}),
    )
    reflection = forms.CharField(
        max_length=3000,
        required=False,
        widget=forms.Textarea(attrs={'rows': 3}),
    )

    def clean_week_start(self):
        week_start = self.cleaned_data['week_start']
        today = timezone.localdate()
        current_week_start = today - timedelta(days=today.weekday())
        if week_start.weekday() != 0:
            raise forms.ValidationError('Choose the Monday that starts the week.')
        if week_start > current_week_start:
            raise forms.ValidationError('You cannot submit a goal for a future week.')
        return week_start


class PodResourceForm(forms.Form):
    title = forms.CharField(max_length=200)
    resource_type = forms.ChoiceField(choices=[('link', 'Link'), ('note', 'Study note')])
    url = forms.URLField(required=False)
    notes = forms.CharField(
        max_length=5000,
        required=False,
        widget=forms.Textarea(attrs={'rows': 4}),
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('resource_type') == 'link' and not cleaned_data.get('url'):
            self.add_error('url', 'Enter a URL for a link resource.')
        if cleaned_data.get('resource_type') == 'note' and not cleaned_data.get('notes'):
            self.add_error('notes', 'Enter the study note.')
        return cleaned_data


class PodMeetingFollowUpForm(forms.Form):
    follow_up_notes = forms.CharField(
        max_length=5000,
        required=False,
        widget=forms.Textarea(attrs={'rows': 4}),
    )


class PodMeetingActionItemForm(forms.Form):
    title = forms.CharField(max_length=200)
    assigned_to = forms.ModelChoiceField(queryset=User.objects.none())
    due_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'date'}),
    )

    def __init__(self, *args, pod, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assigned_to'].queryset = User.objects.filter(
            pod_memberships__pod=pod,
            is_active=True,
        ).order_by('username')


class PodMeetingAttendanceForm(forms.Form):
    present_members = forms.ModelMultipleChoiceField(
        queryset=User.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args, pod, initial=None, **kwargs):
        super().__init__(*args, initial=initial, **kwargs)
        self.fields['present_members'].queryset = User.objects.filter(
            pod_memberships__pod=pod,
            is_active=True,
        ).order_by('username')


class PodMeetingCommentForm(forms.Form):
    body = forms.CharField(
        max_length=3000,
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': 'Share a comment with the Pod...',
        }),
    )


class PodNotificationPreferencesForm(forms.ModelForm):
    class Meta:
        model = PodMember
        fields = [
            'meeting_reminders_enabled',
            'lesson_notifications_enabled',
            'checkin_reminders_enabled',
            'announcement_notifications_enabled',
            'discussion_notifications_enabled',
        ]


class PodMeetingForm(forms.Form):
    title = forms.CharField(max_length=150)
    details = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'rows': 2}),
    )
    scheduled_at = forms.DateTimeField(
        label="Date and time (UTC)",
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S'],
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'type': 'datetime-local'},
        ),
    )
    meeting_url = NormalizedURLField(
        max_length=500,
        required=False,
        label='Conference / call link',
        help_text='Paste Zoom, Google Meet, or Jitsi link (https:// is added automatically if omitted).',
        widget=forms.TextInput(attrs={
            'type': 'text',
            'inputmode': 'url',
            'placeholder': 'https://meet.google.com/... or zoom.us/j/...',
        }),
    )
    generate_instant_link = forms.BooleanField(
        required=False,
        label='Generate an instant conference room link if no link is provided',
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('generate_instant_link') and not cleaned_data.get('meeting_url'):
            cleaned_data['meeting_url'] = generate_conference_room_url(
                cleaned_data.get('title') or 'pod-meeting'
            )
        return cleaned_data


class PodBookForm(forms.Form):
    title = forms.CharField(max_length=200)
    document = forms.FileField(
        help_text='Upload a PDF or Word document (.doc or .docx), up to 25 MB.',
    )
    duration_weeks = forms.IntegerField(
        min_value=1,
        max_value=52,
        initial=4,
        label='Reading schedule (weeks)',
    )

    def clean_document(self):
        document = self.cleaned_data['document']
        if document.size > 25 * 1024 * 1024:
            raise forms.ValidationError('Book file must be 25 MB or smaller.')
        if not document.name.lower().endswith(('.pdf', '.doc', '.docx')):
            raise forms.ValidationError('Upload a PDF or Word document (.doc or .docx).')
        return document


class PodBookReviewForm(forms.Form):
    week_number = forms.ChoiceField(label='Reading week')
    review = forms.CharField(
        max_length=5000,
        widget=forms.Textarea(attrs={
            'rows': 4,
            'placeholder': 'Share what stood out to you this week...',
        }),
    )

    def __init__(self, *args, available_weeks, initial_week=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['week_number'].choices = [
            (week, f'Week {week}') for week in available_weeks
        ]
        if initial_week in available_weeks:
            self.fields['week_number'].initial = initial_week


class PodBookReviewCommentForm(forms.Form):
    body = forms.CharField(
        max_length=2000,
        widget=forms.Textarea(attrs={
            'rows': 2,
            'placeholder': 'Write a comment or reply...',
        }),
    )
    parent_id = forms.IntegerField(required=False, widget=forms.HiddenInput)


class LaunchApprenticePodForm(forms.Form):
    """
    Form used by a Mentor to deploy an Apprentice to lead a new branch Pod.
    """
    apprentice = forms.ModelChoiceField(
        queryset=User.objects.none(),
        widget=forms.Select(attrs={'class': 'w-full p-2 border rounded'}),
        help_text="Select a disciple to appoint as Apprentice Leader"
    )
    new_pod_name = forms.CharField(
        max_length=150,
        widget=forms.TextInput(attrs={'class': 'w-full p-2 border rounded', 'placeholder': 'Name for the Apprentice\'s Pod'})
    )
    new_pod_description = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={'class': 'w-full p-2 border rounded', 'rows': 2, 'placeholder': 'Description for new Pod'})
    )

    def __init__(self, *args, **kwargs):
        leader = kwargs.pop('leader', None)
        super().__init__(*args, **kwargs)
        for field_name in POD_FEATURE_FIELD_NAMES:
            model_field = Pod._meta.get_field(field_name)
            self.fields[field_name] = forms.BooleanField(
                label=model_field.verbose_name,
                help_text=model_field.help_text,
                required=False,
                initial=False,
            )
        if leader:
            # Only allow selecting members from pods led by this leader
            pod_ids = Pod.objects.filter(leader=leader).values_list('id', flat=True)
            member_user_ids = PodMember.objects.filter(pod_id__in=pod_ids).values_list('user_id', flat=True)
            self.fields['apprentice'].queryset = User.objects.filter(id__in=member_user_ids).exclude(id=leader.id)
