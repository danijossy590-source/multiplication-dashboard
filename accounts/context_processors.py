from django.db.utils import OperationalError, ProgrammingError

from .models import Notification, PlatformConference


def unread_notifications(request):
    featured_conference = None
    try:
        featured_conference = (
            PlatformConference.objects.filter(is_active=True)
            .order_by('scheduled_at', '-created_at')
            .first()
        )
    except (OperationalError, ProgrammingError):
        featured_conference = None

    unread_count = 0
    unread_chat_count = 0
    if request.user.is_authenticated:
        unread_count = Notification.objects.filter(
            user=request.user,
            is_read=False,
        ).count()
        unread_chat_count = Notification.objects.filter(
            user=request.user,
            category=Notification.Category.CHAT,
            is_read=False,
        ).count()

    return {
        'unread_notifications': unread_count,
        'unread_chat_notifications': unread_chat_count,
        'featured_conference': featured_conference,
    }
