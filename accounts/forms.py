from django import forms
from django.contrib.auth.forms import UserCreationForm, UserChangeForm
from .models import CustomUser, PlatformConference
from .utils import generate_conference_room_url, normalize_call_url


class SignupRecoveryForm(forms.Form):
    username = forms.CharField(
        max_length=150,
        label='Username used during signup',
        widget=forms.TextInput(attrs={
            'autocomplete': 'username',
            'class': 'mt-1 block w-full rounded-xl border border-slate-300 px-3 py-2',
        }),
    )
    email = forms.EmailField(
        label='Email used during signup',
        widget=forms.EmailInput(attrs={
            'autocomplete': 'email',
            'class': 'mt-1 block w-full rounded-xl border border-slate-300 px-3 py-2',
        }),
    )


class NormalizedURLField(forms.URLField):
    """URLField that automatically prepends https:// when a scheme is omitted."""

    def to_python(self, value):
        return super().to_python(normalize_call_url(value))

class CustomUserCreationForm(UserCreationForm):
    email = forms.EmailField(
        required=True,
        help_text='Used for password recovery.',
    )
    role = forms.ChoiceField(
        choices=[
            ('mentee', 'Mentee'),
            ('mentor', 'Mentor'),
        ],
        initial='mentee',
        required=False,
        help_text='Mentors can create and lead their own Pods.',
    )

    class Meta:
        model = CustomUser
        fields = ('username', 'email', 'role', 'phone_number', 'bio')

    def clean_role(self):
        return self.cleaned_data.get('role') or 'mentee'

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = self.cleaned_data['role']
        if commit:
            user.save()
            self.save_m2m()
        return user


class AdminUserCreationForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = ('username', 'email', 'role', 'phone_number', 'bio')


class CustomUserChangeForm(UserChangeForm):
    class Meta:
        model = CustomUser
        fields = '__all__'

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('role') != 'admin':
            cleaned_data['is_staff'] = False
            cleaned_data['is_superuser'] = False
        return cleaned_data


class ProfileForm(forms.ModelForm):
    class Meta:
        model = CustomUser
        fields = ('first_name', 'last_name', 'email', 'phone_number', 'bio')
        widgets = {
            'first_name': forms.TextInput(attrs={'autocomplete': 'given-name'}),
            'last_name': forms.TextInput(attrs={'autocomplete': 'family-name'}),
            'email': forms.EmailInput(attrs={'autocomplete': 'email'}),
            'phone_number': forms.TextInput(attrs={'autocomplete': 'tel'}),
            'bio': forms.Textarea(attrs={'rows': 5, 'maxlength': 500}),
        }


class PlatformConferenceForm(forms.ModelForm):
    """Form for admins to announce a platform-wide conference and call link."""

    scheduled_at = forms.DateTimeField(
        label='Date and time (UTC)',
        input_formats=['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S'],
        widget=forms.DateTimeInput(
            format='%Y-%m-%dT%H:%M',
            attrs={'type': 'datetime-local'},
        ),
    )
    call_url = NormalizedURLField(
        max_length=500,
        required=False,
        label='Conference call link',
        help_text='Paste your Zoom, Google Meet, YouTube Live, or Jitsi link (https:// is added automatically if omitted).',
        widget=forms.TextInput(attrs={'placeholder': 'https://meet.google.com/... or zoom.us/j/...'}),
    )
    generate_instant_link = forms.BooleanField(
        required=False,
        label='Generate an instant Jitsi conference room link if no link is provided',
    )
    notify_all_users = forms.BooleanField(
        required=False,
        initial=True,
        label='Send in-app notification to all active users',
    )

    class Meta:
        model = PlatformConference
        fields = ['title', 'summary', 'scheduled_at', 'call_url', 'is_active']
        widgets = {
            'title': forms.TextInput(attrs={'placeholder': 'e.g., Camp of Gilgal Global Discipleship Conference'}),
            'summary': forms.Textarea(attrs={'rows': 4, 'placeholder': 'Share the conference theme, speakers, and joining instructions...'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('generate_instant_link') and not cleaned_data.get('call_url'):
            cleaned_data['call_url'] = generate_conference_room_url(
                cleaned_data.get('title') or 'conference'
            )
        return cleaned_data