import hashlib
import logging
import os
import re
import smtplib
import uuid
import calendar
from collections import Counter
from datetime import date, datetime
from pathlib import Path
from datetime import timedelta

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.mail import send_mass_mail
from django.db import transaction
from django.db.models import Q
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseForbidden,
    HttpResponseNotFound,
    HttpResponseNotModified,
)
from django.utils import timezone, formats
from django.utils.dateparse import parse_date
from django.utils.text import slugify
from django.urls import reverse
from django.views.decorators.http import require_POST
from accounts.models import Notification
from accounts.utils import notify_user
from config.confirmations import render_confirmation
from curriculum.models import Lesson
from .books import (
    PodBookDocumentError,
    get_cached_section_pdf_path,
    get_or_create_section_pdf_path,
    prepare_book_document,
)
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
    PodMentor,
    PodMessage,
    PodPrivateMessage,
    PodDailyCheckIn,
    PodAnnouncement,
    PodPrayerRequest,
    PodWeeklyGoal,
    PodResource,
    PodMeetingAttendance,
    PodMeetingActionItem,
    PodMeetingComment,
)
from .forms import (
    AddMemberForm,
    AssignMentorsForm,
    JoinPodForm,
    LaunchApprenticePodForm,
    PodBookForm,
    PodBookReviewCommentForm,
    PodBookReviewForm,
    PodForm,
    PodMeetingForm,
    PodMessageForm,
    PodPrivateMessageForm,
    PodDailyCheckInForm,
    PodAnnouncementForm,
    PodPrayerRequestForm,
    PodWeeklyGoalForm,
    PodResourceForm,
    PodMeetingFollowUpForm,
    PodMeetingActionItemForm,
    PodMeetingAttendanceForm,
    PodMeetingCommentForm,
    PodNotificationPreferencesForm,
    PodFeatureSettingsForm,
    POD_FEATURE_FIELD_NAMES,
)

logger = logging.getLogger(__name__)

User = get_user_model()


def user_has_pod_access(user, pod):
    if not user.is_authenticated:
        return False
    if user.is_staff or user.is_superuser:
        return True
    if pod.leader_id == user.id:
        return True
    if PodMember.objects.filter(pod=pod, user=user).exists():
        return True
    if PodMentor.objects.filter(pod=pod, mentor=user).exists():
        return True
    if ApprenticeOversight.objects.filter(apprentice_pod=pod, mentor=user).exists():
        return True
    return False


def user_can_participate_in_pod(user, pod):
    if not user.is_authenticated:
        return False
    return (
        user.is_staff
        or user.is_superuser
        or pod.leader_id == user.id
        or PodMember.objects.filter(pod=pod, user=user).exists()
        or PodMentor.objects.filter(pod=pod, mentor=user).exists()
    )


def _notify_pod_chat_recipients(pod, author, related_url):
    memberships = list(
        pod.memberships.select_related('user').filter(user__is_active=True)
    )
    membership_preferences = {
        membership.user_id: membership.discussion_notifications_enabled
        for membership in memberships
    }
    recipients = {
        membership.user_id: membership.user
        for membership in memberships
        if membership.discussion_notifications_enabled
    }

    if pod.leader.is_active and (
        pod.leader_id not in membership_preferences
        or membership_preferences[pod.leader_id]
    ):
        recipients[pod.leader_id] = pod.leader

    for assignment in pod.mentors.select_related('mentor').filter(mentor__is_active=True):
        mentor = assignment.mentor
        if (
            mentor.pk not in membership_preferences
            or membership_preferences[mentor.pk]
        ):
            recipients[mentor.pk] = mentor

    recipients.pop(author.pk, None)
    for recipient in recipients.values():
        notify_user(
            recipient,
            f'New message in {pod.name} Pod chat',
            f'{author.get_username()} posted a new message in {pod.name}.',
            related_url,
            category=Notification.Category.CHAT,
        )


@login_required
def pod_list_view(request):
    """
    Displays:
    1. Pods led by the user.
    2. Pods where user is a member/apprentice.
    3. Pods overseen by user (Apprentice Oversight).
    """
    my_leading_pods = Pod.objects.filter(leader=request.user)
    my_memberships = PodMember.objects.filter(user=request.user).exclude(pod__leader=request.user)
    my_oversight_pods = ApprenticeOversight.objects.filter(mentor=request.user)
    is_admin = request.user.is_staff or request.user.is_superuser
    can_create_pod = is_admin or request.user.role == 'mentor'
    if is_admin:
        initial_tab = 'all'
    elif my_leading_pods.exists():
        initial_tab = 'leading'
    elif my_memberships.exists():
        initial_tab = 'participating'
    elif my_oversight_pods.exists():
        initial_tab = 'oversight'
    else:
        initial_tab = 'join'

    context = {
        'my_leading_pods': my_leading_pods,
        'my_memberships': my_memberships,
        'my_oversight_pods': my_oversight_pods,
        'all_pods': Pod.objects.select_related('leader').order_by('name')
        if is_admin
        else Pod.objects.none(),
        'is_admin': is_admin,
        'can_create_pod': can_create_pod,
        'can_launch_apprentice_pod': can_create_pod and my_leading_pods.exists(),
        'initial_tab': initial_tab,
        'join_form': JoinPodForm(),
    }
    return render(request, 'pods/pod_list.html', context)


@login_required
def pod_join_view(request):
    if request.method == 'POST':
        form = JoinPodForm(request.POST)
        if form.is_valid():
            pod = Pod.objects.filter(
                join_code=form.cleaned_data['code'],
                status='active',
            ).first()
            if not pod:
                form.add_error('code', 'That code is invalid or the Pod is not accepting members.')
            else:
                _, created = PodMember.objects.get_or_create(
                    pod=pod,
                    user=request.user,
                    defaults={'role': 'MEMBER'},
                )
                if created:
                    messages.success(request, f"You joined '{pod.name}'.")
                else:
                    messages.info(request, f"You are already part of '{pod.name}'.")
                return redirect('pod_detail', pod_id=pod.pk)
    else:
        form = JoinPodForm()

    return render(request, 'pods/pod_join.html', {'form': form})


@login_required
def pod_create_view(request):
    """
    Creates a new Pod and automatically adds the user as Leader.
    """
    is_admin = request.user.is_staff or request.user.is_superuser
    if not is_admin and request.user.role != 'mentor':
        return HttpResponseForbidden('Only mentors and admins can create Pods.')

    if request.method == 'POST':
        form = PodForm(request.POST, is_admin=is_admin)
        if form.is_valid():
            with transaction.atomic():
                pod = form.save(commit=False)
                pod.leader = form.cleaned_data['leader'] if is_admin else request.user
                pod.created_by = request.user
                pod.save()
                PodMember.objects.create(pod=pod, user=pod.leader, role='LEADER')
                if is_admin:
                    PodMentor.objects.bulk_create(
                        [PodMentor(pod=pod, mentor=mentor) for mentor in form.cleaned_data['mentors']]
                    )
            notify_user(request.user, 'Pod created', f"You created the pod '{pod.name}'.", f'/pods/{pod.id}/')
            if pod.leader != request.user:
                notify_user(
                    pod.leader,
                    'Pod leadership assigned',
                    f"You are the leader of '{pod.name}'.",
                    f'/pods/{pod.id}/',
                )
            messages.success(request, f"Pod '{pod.name}' created successfully!")
            return redirect('pod_detail', pod_id=pod.id)
    else:
        form = PodForm(is_admin=is_admin)

    return render(request, 'pods/pod_form.html', {'form': form, 'title': 'Create New Pod'})


@login_required
def pod_detail_view(request, pod_id):
    """
    Displays Pod details, members, and management options based on user access levels.
    """
    pod = get_object_or_404(Pod, id=pod_id)

    # Determine user permissions for this specific Pod
    is_leader = (pod.leader == request.user)
    is_member = PodMember.objects.filter(pod=pod, user=request.user).exists()
    is_overseers = ApprenticeOversight.objects.filter(apprentice_pod=pod, mentor=request.user).exists()
    is_admin = request.user.is_staff or request.user.is_superuser
    is_mentor = PodMentor.objects.filter(pod=pod, mentor=request.user).exists()
    can_manage_features = is_admin or (
        request.user.role == 'mentor'
        and pod.created_by_id == request.user.pk
    )
    can_manage_join_code = is_admin or (
        request.user.role == 'mentor'
        and (is_leader or pod.created_by_id == request.user.pk)
    )
    initial_pod_tab = 'members'
    if request.method == 'POST':
        if 'assign_book' in request.POST or 'submit_book_review' in request.POST:
            initial_pod_tab = 'reading'
        elif 'save_daily_checkin' in request.POST:
            initial_pod_tab = 'daily-life'
        elif 'send_message' in request.POST:
            initial_pod_tab = 'chat'
        elif 'schedule_meeting' in request.POST:
            initial_pod_tab = 'meetings'
        elif any(
            action in request.POST
            for action in (
                'save_pod_features',
                'save_notification_preferences',
                'toggle_daily_checkins',
                'rotate_join_code',
            )
        ):
            initial_pod_tab = 'settings'

    # Access security check
    if not user_has_pod_access(request.user, pod):
        messages.error(request, "You do not have permission to view this Pod.")
        return redirect('pod_list')

    pod_chat_url = f'{reverse("pod_detail", args=[pod.pk])}#pod-chat'
    if request.method == 'GET':
        Notification.objects.filter(
            user=request.user,
            category=Notification.Category.CHAT,
            related_url=pod_chat_url,
            is_read=False,
        ).update(is_read=True)

    members = pod.memberships.select_related('user').all()
    current_membership = PodMember.objects.filter(pod=pod, user=request.user).first()
    private_chat_members = list(
        pod.memberships.select_related('user').exclude(user=pod.leader)
    )
    private_chat_urls = {
        reverse('pod_private_chat', args=[pod.pk, membership.user_id])
        for membership in private_chat_members
    }
    if is_member and not is_leader:
        private_chat_urls.add(
            reverse('pod_private_chat', args=[pod.pk, request.user.pk])
        )
    private_message_counts = Counter(
        request.user.notifications.filter(
            category=Notification.Category.CHAT,
            is_read=False,
            related_url__in=private_chat_urls,
        ).values_list('related_url', flat=True)
    )
    for membership in private_chat_members:
        private_url = reverse(
            'pod_private_chat',
            args=[pod.pk, membership.user_id],
        )
        membership.unread_message_count = private_message_counts.get(private_url, 0)
    unread_private_chat_count = 0
    if is_member and not is_leader:
        private_url = reverse(
            'pod_private_chat',
            args=[pod.pk, request.user.pk],
        )
        unread_private_chat_count = private_message_counts.get(private_url, 0)

    can_manage_members = is_leader or is_admin
    can_manage_daily_checkins = can_manage_features
    can_participate = user_can_participate_in_pod(request.user, pod)
    add_member_form = AddMemberForm()
    assign_mentors_form = AssignMentorsForm(
        initial={'mentors': pod.mentors.values_list('mentor_id', flat=True)}
    )
    message_form = PodMessageForm()
    meeting_form = PodMeetingForm()
    notification_preferences_form = (
        PodNotificationPreferencesForm(instance=current_membership)
        if current_membership else None
    )
    book = (
        pod.reading_books.filter(is_current=True).first()
        if pod.book_club_enabled
        else None
    )
    book_form = PodBookForm()
    pod_feature_form = PodFeatureSettingsForm(instance=pod)
    book_review_form = None
    book_weeks = []
    available_week_count = 0
    book_completion_percent = 0
    today = timezone.localdate()
    selected_date = today
    month_value = request.GET.get('month', '')
    if month_value:
        try:
            selected_month = datetime.strptime(month_value, '%Y-%m').date().replace(day=1)
        except ValueError:
            messages.error(request, 'Choose a valid month for the daily check-in calendar.')
            selected_month = today.replace(day=1)
        if selected_month > today.replace(day=1):
            messages.info(request, 'Future months are not available in the daily check-in calendar.')
            selected_month = today.replace(day=1)
    else:
        selected_month = today.replace(day=1)

    date_value = request.POST.get('date') if request.method == 'POST' else request.GET.get('date')
    if date_value:
        parsed_date = parse_date(date_value)
        if parsed_date:
            selected_date = parsed_date
        elif request.method == 'GET':
            messages.error(request, 'Choose a valid date for the daily check-in calendar.')
    elif month_value:
        selected_date = selected_month.replace(
            day=min(today.day, calendar.monthrange(selected_month.year, selected_month.month)[1]),
        )
    if date_value:
        selected_month = selected_date.replace(day=1)

    daily_checkin_form = PodDailyCheckInForm(
        request.POST if 'save_daily_checkin' in request.POST else None,
        initial={'date': selected_date},
    )

    if book:
        days_since_start = (timezone.localdate() - book.started_on).days
        available_week_count = min(
            book.duration_weeks,
            max(0, days_since_start // 7 + 1),
        )
        available_weeks = list(range(1, available_week_count + 1))
        if available_weeks:
            current_week = available_weeks[-1]
            book_review_form = PodBookReviewForm(
                available_weeks=available_weeks,
                initial_week=current_week,
            )
        sections_by_week = {
            section.week_number: section
            for section in book.sections.all()
        }
        section_progress = list(
            PodBookSectionProgress.objects.filter(
                section__book=book,
            ).select_related('section', 'user')
        )
        completed_section_users = {
            (progress.section_id, progress.user_id)
            for progress in section_progress
        }
        current_user_completed_sections = sum(
            (section.pk, request.user.pk) in completed_section_users
            for section in sections_by_week.values()
        )
        if sections_by_week:
            book_completion_percent = (
                current_user_completed_sections * 100 // len(sections_by_week)
            )
        reviews = list(book.reviews.filter(
            week_number__lte=available_week_count,
        ).select_related('user'))
        reviews_by_week = {}
        reviews_by_id = {review.pk: review for review in reviews}
        reviews_by_week_user = {}
        for review in reviews:
            reviews_by_week.setdefault(review.week_number, []).append(review)
            reviews_by_week_user[(review.week_number, review.user_id)] = review
            review.comment_threads = []
        comments = PodBookReviewComment.objects.filter(
            review__in=reviews,
        ).select_related('author', 'parent').order_by('created_at')
        comments_by_id = {}
        for comment in comments:
            comment.thread_replies = []
            if comment.parent_id and comment.parent_id in comments_by_id:
                comments_by_id[comment.parent_id].thread_replies.append(comment)
            else:
                review = reviews_by_id.get(comment.review_id)
                if review:
                    review.comment_threads.append(comment)
            comments_by_id[comment.pk] = comment
        today = timezone.localdate()
        book_weeks = []
        for week in range(1, book.duration_weeks + 1):
            due_on = book.started_on + timedelta(days=week * 7)
            week_started = book.started_on + timedelta(days=(week - 1) * 7) <= today
            section = sections_by_week.get(week)
            section_is_complete = (
                section is not None
                and (section.pk, request.user.pk) in completed_section_users
            )
            member_progress = []
            for member in members:
                review_exists = (week, member.user_id) in reviews_by_week_user
                section_complete = (
                    section is not None
                    and (section.pk, member.user_id) in completed_section_users
                )
                member_progress.append({
                    'user': member.user,
                    'review_status': (
                        'reviewed'
                        if review_exists
                        else 'behind'
                        if due_on <= today
                        else 'in_progress'
                        if week_started
                        else 'upcoming'
                    ),
                    'reading_status': (
                        'complete'
                        if section_complete
                        else 'behind'
                        if due_on <= today
                        else 'in_progress'
                        if week_started
                        else 'upcoming'
                    ),
                })
            book_weeks.append({
                'number': week,
                'starts_on': book.started_on + timedelta(days=(week - 1) * 7),
                'due_on': due_on,
                'section': section,
                'section_title_is_page_range': (
                    section is not None
                    and section.title == f'Pages {section.start_page}-{section.end_page}'
                ),
                'section_status': (
                    'complete'
                    if section_is_complete
                    else 'behind'
                    if due_on <= today
                    else 'in_progress'
                    if week_started
                    else 'upcoming'
                ),
                'reviews': reviews_by_week.get(week, []) if week <= available_week_count else [],
                'reviewed_count': sum(
                    (week, member.user_id) in reviews_by_week_user
                    for member in members
                ),
                'member_progress': member_progress,
            })

    if request.method == 'POST' and 'save_pod_features' in request.POST:
        if not can_manage_features:
            return HttpResponseForbidden(
                'Only the mentor who created this Pod or an admin can change its features.'
            )
        pod_feature_form = PodFeatureSettingsForm(request.POST, instance=pod)
        if pod_feature_form.is_valid():
            pod_feature_form.save()
            messages.success(
                request,
                'Pod features were updated. Existing Pod data is preserved when a feature is disabled.',
            )
            return redirect('pod_detail', pod_id=pod.pk)
    elif request.method == 'POST' and 'save_notification_preferences' in request.POST:
        if not current_membership:
            return HttpResponseForbidden('Only Pod members can update their notification preferences.')
        notification_preferences_form = PodNotificationPreferencesForm(
            request.POST,
            instance=current_membership,
        )
        if notification_preferences_form.is_valid():
            notification_preferences_form.save()
            messages.success(request, 'Your Pod notification preferences were saved.')
            return redirect('pod_detail', pod_id=pod.pk)
    elif request.method == 'POST' and 'toggle_daily_checkins' in request.POST:
        if not can_manage_daily_checkins:
            return HttpResponseForbidden(
                'Only the mentor who created this Pod or an admin can change its features.'
            )
        pod.daily_checkins_enabled = request.POST.get('daily_checkins_enabled') == 'on'
        pod.save(update_fields=['daily_checkins_enabled'])
        if pod.daily_checkins_enabled:
            messages.success(request, 'Daily prayer and devotional check-ins are enabled.')
        else:
            messages.success(request, 'Daily prayer and devotional check-ins are disabled.')
        return redirect('pod_detail', pod_id=pod.pk)
    elif request.method == 'POST' and 'save_daily_checkin' in request.POST:
        if not pod.daily_checkins_enabled or not (is_leader or is_member):
            return HttpResponseForbidden('Daily check-ins are not available to you in this Pod.')
        if daily_checkin_form.is_valid():
            selected_date = daily_checkin_form.cleaned_data['date']
            PodDailyCheckIn.objects.update_or_create(
                pod=pod,
                user=request.user,
                date=selected_date,
                defaults={
                    'prayer_hours': daily_checkin_form.cleaned_data['prayer_hours'] or 0,
                    'prayer_minutes': daily_checkin_form.cleaned_data['prayer_minutes'] or 0,
                    'devotional_notes': daily_checkin_form.cleaned_data['devotional_notes'],
                },
            )
            messages.success(request, 'Your daily check-in was saved.')
            return redirect(
                f"{reverse('pod_detail', args=[pod.pk])}?date={selected_date.isoformat()}#daily-checkins"
            )
    elif (
        request.method == 'POST'
        and 'assign_book' in request.POST
        and not pod.book_club_enabled
    ):
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')
    elif can_manage_members and request.method == 'POST' and 'assign_book' in request.POST:
        book_form = PodBookForm(request.POST, request.FILES)
        if book_form.is_valid():
            uploaded_document = book_form.cleaned_data['document']
            try:
                reader_pdf_content, section_plan = prepare_book_document(
                    uploaded_document,
                    book_form.cleaned_data['duration_weeks'],
                )
            except PodBookDocumentError as error:
                book_form.add_error('document', str(error))
            else:
                with transaction.atomic():
                    pod.reading_books.filter(is_current=True).update(is_current=False)
                    book = PodBook.objects.create(
                        pod=pod,
                        title=book_form.cleaned_data['title'],
                        document=uploaded_document,
                        duration_weeks=book_form.cleaned_data['duration_weeks'],
                        assigned_by=request.user,
                    )
                    if Path(book.document.name).suffix.lower() == '.pdf':
                        book.reader_pdf.name = book.document.name
                        book.save(update_fields=['reader_pdf'])
                    else:
                        reader_name = (
                            f'{slugify(book.title) or "pod-book"}-'
                            f'{uuid.uuid4().hex}.pdf'
                        )
                        book.reader_pdf.save(
                            reader_name,
                            ContentFile(reader_pdf_content),
                            save=True,
                        )
                    PodBookSection.objects.bulk_create([
                        PodBookSection(book=book, **section)
                        for section in section_plan
                    ])
                messages.success(request, f"'{book.title}' is ready to read in {pod.name}.")
                return redirect('pod_detail', pod_id=pod.id)
    elif (
        request.method == 'POST'
        and 'submit_book_review' in request.POST
        and not pod.book_club_enabled
    ):
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')
    elif can_participate and book and request.method == 'POST' and 'submit_book_review' in request.POST:
        days_since_start = (timezone.localdate() - book.started_on).days
        available_week_count = min(
            book.duration_weeks,
            max(0, days_since_start // 7 + 1),
        )
        available_weeks = list(range(1, available_week_count + 1))
        current_week = available_weeks[-1] if available_weeks else None
        book_review_form = PodBookReviewForm(
            request.POST,
            available_weeks=available_weeks,
            initial_week=current_week,
        )
        if book_review_form.is_valid():
            week_number = int(book_review_form.cleaned_data['week_number'])
            PodBookReview.objects.update_or_create(
                book=book,
                user=request.user,
                week_number=week_number,
                defaults={'review': book_review_form.cleaned_data['review']},
            )
            messages.success(request, f'Your week {week_number} book review was saved.')
            return redirect('pod_detail', pod_id=pod.id)
    elif can_manage_members and request.method == 'POST' and 'add_member' in request.POST:
        add_member_form = AddMemberForm(request.POST)
        if add_member_form.is_valid():
            username = add_member_form.cleaned_data['username']
            role = add_member_form.cleaned_data['role']
            try:
                user_to_add = User.objects.get(username=username)
                if PodMember.objects.filter(pod=pod, user=user_to_add).exists():
                    messages.warning(request, f"User {username} is already in this Pod.")
                else:
                    PodMember.objects.create(pod=pod, user=user_to_add, role=role)
                    messages.success(request, f"Added {username} to {pod.name}.")
                    return redirect('pod_detail', pod_id=pod.id)
            except User.DoesNotExist:
                messages.error(request, f"User '{username}' does not exist.")
    elif request.method == 'POST' and 'rotate_join_code' in request.POST:
        if not can_manage_join_code:
            return HttpResponseForbidden('Only the Pod mentor who created it or an admin can manage its join code.')
        pod.rotate_join_code()
        messages.success(request, f"A new access code was generated for '{pod.name}'. The old code no longer works.")
        return redirect('pod_detail', pod_id=pod.id)
    elif is_admin and request.method == 'POST' and 'assign_mentors' in request.POST:
        assign_mentors_form = AssignMentorsForm(request.POST)
        if assign_mentors_form.is_valid():
            selected_mentors = assign_mentors_form.cleaned_data['mentors']
            with transaction.atomic():
                pod.mentors.exclude(mentor__in=selected_mentors).delete()
                PodMentor.objects.bulk_create(
                    [
                        PodMentor(pod=pod, mentor=mentor)
                        for mentor in selected_mentors
                        if not pod.mentors.filter(mentor=mentor).exists()
                    ]
                )
            messages.success(request, f"Mentors updated for {pod.name}.")
            return redirect('pod_detail', pod_id=pod.id)
    elif (
        request.method == 'POST'
        and 'send_message' in request.POST
        and not pod.group_chat_enabled
    ):
        return HttpResponseForbidden('Group chat is disabled for this Pod.')
    elif can_participate and request.method == 'POST' and 'send_message' in request.POST:
        message_form = PodMessageForm(request.POST)
        if message_form.is_valid():
            PodMessage.objects.create(
                pod=pod,
                author=request.user,
                body=message_form.cleaned_data['body'],
            )
            _notify_pod_chat_recipients(pod, request.user, pod_chat_url)
            return redirect('pod_detail', pod_id=pod.id)
    elif (
        request.method == 'POST'
        and 'schedule_meeting' in request.POST
        and not pod.meetings_enabled
    ):
        return HttpResponseForbidden('Meetings are disabled for this Pod.')
    elif can_participate and request.method == 'POST' and 'schedule_meeting' in request.POST:
        meeting_form = PodMeetingForm(request.POST)
        if meeting_form.is_valid():
            meeting = PodMeeting.objects.create(
                pod=pod,
                created_by=request.user,
                title=meeting_form.cleaned_data['title'],
                details=meeting_form.cleaned_data['details'],
                scheduled_at=meeting_form.cleaned_data['scheduled_at'],
                meeting_url=meeting_form.cleaned_data['meeting_url'],
            )
            _notify_pod_meeting(meeting, request.user)
            recipient_emails = set(
                pod.memberships.filter(user__is_active=True)
                .exclude(user__email='')
                .values_list('user__email', flat=True)
            )
            if pod.leader.is_active and pod.leader.email:
                recipient_emails.add(pod.leader.email)
            recipient_emails.update(
                pod.mentors.filter(mentor__is_active=True)
                .exclude(mentor__email='')
                .values_list('mentor__email', flat=True)
            )
            meeting_details = [
                f'A new meeting has been scheduled for {pod.name}.',
                f'Title: {meeting.title}',
                f"When: {formats.date_format(timezone.localtime(meeting.scheduled_at), 'DATETIME_FORMAT')}",
            ]
            if meeting.details:
                meeting_details.append(f'Details: {meeting.details}')
            if meeting.meeting_url:
                meeting_details.append(f'Meeting link: {meeting.meeting_url}')
            emails = [
                (
                    f'New Pod meeting: {meeting.title}',
                    '\n\n'.join(meeting_details),
                    None,
                    [email],
                )
                for email in sorted(recipient_emails)
            ]
            try:
                send_mass_mail(emails, fail_silently=False)
            except (smtplib.SMTPException, OSError):
                logger.exception('Could not send Pod meeting email notifications.')
                messages.error(
                    request,
                    'The meeting was scheduled, but we could not send its email notifications.',
                )
                return redirect('pod_detail', pod_id=pod.id)
            messages.success(request, "Pod meeting scheduled.")
            return redirect('pod_detail', pod_id=pod.id)
        messages.error(request, 'Please correct the errors in the meeting form.')

    can_view_daily_checkins = (
        pod.daily_checkins_enabled
        and (is_leader or is_member)
    )
    daily_checkin_weeks = []
    daily_checkin_entries = []
    daily_member_statuses = []
    selected_daily_checkin = None
    previous_month = (
        selected_month.replace(day=1) - timedelta(days=1)
    ).replace(day=1)
    next_month = (
        selected_month.replace(day=28) + timedelta(days=4)
    ).replace(day=1)
    if can_view_daily_checkins:
        member_user_ids = [member.user_id for member in members]
        month_entries = list(
            pod.daily_checkins.filter(
                user_id__in=member_user_ids,
                date__year=selected_month.year,
                date__month=selected_month.month,
            ).select_related('user')
        )
        entries_by_member_and_date = {
            (entry.user_id, entry.date): entry
            for entry in month_entries
        }
        entries_by_date = {}
        for entry in month_entries:
            entries_by_date.setdefault(entry.date, []).append(entry)

        for week in calendar.monthcalendar(selected_month.year, selected_month.month):
            calendar_week = []
            for day in week:
                if not day:
                    calendar_week.append(None)
                    continue
                day_date = selected_month.replace(day=day)
                day_entries = entries_by_date.get(day_date, [])
                calendar_week.append({
                    'day': day,
                    'date': day_date.isoformat(),
                    'selected': day_date == selected_date,
                    'future': day_date > today,
                    'has_checkin': bool(day_entries) if is_leader else (
                        (request.user.pk, day_date) in entries_by_member_and_date
                    ),
                    'checkin_count': len(day_entries) if is_leader else 0,
                })
            daily_checkin_weeks.append(calendar_week)

        selected_daily_checkin = entries_by_member_and_date.get(
            (request.user.pk, selected_date)
        )
        if is_leader:
            daily_checkin_entries = entries_by_date.get(selected_date, [])
            checkins_by_user = {
                entry.user_id: entry
                for entry in daily_checkin_entries
            }
            daily_member_statuses = [
                {
                    'user': member.user,
                    'checkin': checkins_by_user.get(member.user_id),
                }
                for member in members
            ]
        if request.method == 'GET':
            daily_checkin_form = PodDailyCheckInForm(initial={
                'date': selected_date,
                'prayer_hours': (
                    selected_daily_checkin.prayer_hours
                    if selected_daily_checkin else 0
                ),
                'prayer_minutes': (
                    selected_daily_checkin.prayer_minutes
                    if selected_daily_checkin else 0
                ),
                'devotional_notes': (
                    selected_daily_checkin.devotional_notes
                    if selected_daily_checkin else ''
                ),
            })

    context = {
        'pod': pod,
        'initial_pod_tab': initial_pod_tab,
        'members': members,
        'mentors': pod.mentors.select_related('mentor').all(),
        'chat_messages': pod.messages.select_related('author').all(),
        'private_chat_members': private_chat_members,
        'unread_private_chat_count': unread_private_chat_count,
        'meetings': pod.meetings.select_related('created_by').all(),
        'is_leader': is_leader,
        'is_member': is_member,
        'is_overseers': is_overseers,
        'is_admin': is_admin,
        'is_mentor': is_mentor,
        'can_manage_features': can_manage_features,
        'can_manage_join_code': can_manage_join_code,
        'pod_feature_form': pod_feature_form,
        'can_manage_members': can_manage_members,
        'can_participate': can_participate,
        'add_member_form': add_member_form,
        'assign_mentors_form': assign_mentors_form,
        'message_form': message_form,
        'meeting_form': meeting_form,
        'can_manage_daily_checkins': can_manage_daily_checkins,
        'notification_preferences_form': notification_preferences_form,
        'can_view_daily_checkins': can_view_daily_checkins,
        'daily_checkin_form': daily_checkin_form,
        'daily_checkin_weeks': daily_checkin_weeks,
        'daily_checkin_entries': daily_checkin_entries,
        'daily_member_statuses': daily_member_statuses,
        'selected_daily_checkin': selected_daily_checkin,
        'selected_date': selected_date,
        'selected_month': selected_month,
        'previous_month': previous_month,
        'next_month': next_month,
        'can_advance_checkin_month': selected_month < today.replace(day=1),
        'book': book,
        'book_form': book_form,
        'book_review_form': book_review_form,
        'book_weeks': book_weeks,
        'book_completion_percent': book_completion_percent,
        'available_week_count': available_week_count,
        'can_manage_book': can_manage_members,
        'can_delete_book': (
            book is not None
            and is_leader
            and book.assigned_by_id == request.user.pk
        ),
        'can_review_book': can_participate,
    }
    return render(request, 'pods/pod_detail.html', context)


@login_required
def pod_private_chat_view(request, pod_id, member_id):
    pod = get_object_or_404(Pod.objects.select_related('leader'), pk=pod_id)
    membership = get_object_or_404(
        PodMember.objects.select_related('user'),
        pod=pod,
        user_id=member_id,
    )
    member = membership.user
    if member.pk == pod.leader_id or request.user.pk not in (member.pk, pod.leader_id):
        return HttpResponseForbidden('Only this Pod member and its leader can view this conversation.')
    if not pod.private_chat_enabled:
        return HttpResponseForbidden('Private chat is disabled for this Pod.')

    conversation = PodPrivateMessage.objects.filter(
        pod=pod,
        member=member,
    ).select_related('sender')
    form = PodPrivateMessageForm(request.POST or None)
    private_chat_url = reverse(
        'pod_private_chat',
        args=[pod.pk, member.pk],
    )
    if request.method == 'GET':
        Notification.objects.filter(
            user=request.user,
            category=Notification.Category.CHAT,
            related_url=private_chat_url,
            is_read=False,
        ).update(is_read=True)

    if request.method == 'POST' and form.is_valid():
        is_new_chat = not conversation.exists()
        PodPrivateMessage.objects.create(
            pod=pod,
            member=member,
            sender=request.user,
            body=form.cleaned_data['body'],
        )
        recipient = pod.leader if request.user.pk == member.pk else member
        recipient_membership = PodMember.objects.filter(
            pod=pod,
            user=recipient,
        ).first()
        if recipient.is_active and (
            recipient_membership is None
            or recipient_membership.discussion_notifications_enabled
        ):
            notify_user(
                recipient,
                (
                    f'New private chat in {pod.name}'
                    if is_new_chat
                    else f'New private message from {request.user.get_username()}'
                ),
                f'You have a new private message in {pod.name}.',
                private_chat_url,
                category=Notification.Category.CHAT,
            )
        return redirect(
            'pod_private_chat',
            pod_id=pod.pk,
            member_id=member.pk,
        )

    return render(request, 'pods/private_chat.html', {
        'pod': pod,
        'member': member,
        'messages': conversation,
        'form': form,
    })


@login_required
def pod_community_view(request, pod_id):
    pod = get_object_or_404(Pod, pk=pod_id)
    if not user_has_pod_access(request.user, pod):
        return HttpResponseForbidden('You do not have access to this Pod.')
    if not pod.learning_space_enabled:
        return HttpResponseForbidden('The Pod learning space is disabled.')

    is_leader = pod.leader_id == request.user.pk
    is_admin = request.user.is_staff or request.user.is_superuser
    can_manage = is_leader or is_admin
    can_participate = user_can_participate_in_pod(request.user, pod)
    membership = PodMember.objects.filter(pod=pod, user=request.user).first()
    today = timezone.localdate()
    current_week = today - timedelta(days=today.weekday())
    selected_week = current_week
    week_value = request.GET.get('week', '')
    if week_value:
        requested_week = parse_date(week_value)
        if (
            not requested_week
            or requested_week.weekday() != 0
            or requested_week > current_week
        ):
            messages.error(request, 'Choose a past or current Monday for the weekly goal.')
        else:
            selected_week = requested_week

    announcement_form = PodAnnouncementForm()
    prayer_request_form = PodPrayerRequestForm()
    resource_form = PodResourceForm()
    weekly_goal_form = PodWeeklyGoalForm(initial={'week_start': selected_week})
    if request.method == 'POST' and 'publish_announcement' in request.POST:
        if not can_manage:
            return HttpResponseForbidden('Only Pod leaders can post announcements.')
        announcement_form = PodAnnouncementForm(request.POST)
        if announcement_form.is_valid():
            announcement = PodAnnouncement.objects.create(
                pod=pod,
                author=request.user,
                title=announcement_form.cleaned_data['title'],
                body=announcement_form.cleaned_data['body'],
                call_url=announcement_form.cleaned_data['call_url'],
                is_pinned=announcement_form.cleaned_data['is_pinned'],
            )
            community_url = reverse('pod_community', args=[pod.pk])
            for member in pod.memberships.select_related('user').filter(
                user__is_active=True,
                announcement_notifications_enabled=True,
            ).exclude(user=request.user):
                notify_user(
                    member.user,
                    f'New announcement in {pod.name}',
                    announcement.title,
                    community_url,
                )
            messages.success(request, 'Your Pod announcement was posted.')
            return redirect('pod_community', pod_id=pod.pk)
        messages.error(request, 'Please correct the errors in the announcement form.')
    elif request.method == 'POST' and 'add_resource' in request.POST:
        if not can_manage:
            return HttpResponseForbidden('Only Pod leaders can add learning resources.')
        resource_form = PodResourceForm(request.POST)
        if resource_form.is_valid():
            PodResource.objects.create(
                pod=pod,
                created_by=request.user,
                **resource_form.cleaned_data,
            )
            messages.success(request, 'The resource was added to the Pod learning shelf.')
            return redirect('pod_community', pod_id=pod.pk)
    elif request.method == 'POST' and 'add_prayer_request' in request.POST:
        if not can_participate:
            return HttpResponseForbidden('Only Pod participants can share prayer requests.')
        prayer_request_form = PodPrayerRequestForm(request.POST)
        if prayer_request_form.is_valid():
            prayer_request = PodPrayerRequest.objects.create(
                pod=pod,
                author=request.user,
                **prayer_request_form.cleaned_data,
            )
            if prayer_request.visibility == 'pod':
                for member in pod.memberships.select_related('user').filter(
                    user__is_active=True,
                    discussion_notifications_enabled=True,
                ).exclude(user=request.user):
                    notify_user(
                        member.user,
                        f'Prayer request in {pod.name}',
                        prayer_request.title,
                        reverse('pod_community', args=[pod.pk]),
                    )
            if pod.leader_id != request.user.pk:
                notify_user(
                    pod.leader,
                    f'Prayer request in {pod.name}',
                    prayer_request.title,
                    reverse('pod_community', args=[pod.pk]),
                )
            messages.success(request, 'Your prayer request was shared.')
            return redirect('pod_community', pod_id=pod.pk)
    elif request.method == 'POST' and 'save_weekly_goal' in request.POST:
        if not membership and not is_leader:
            return HttpResponseForbidden('Only Pod members can save a weekly goal.')
        weekly_goal_form = PodWeeklyGoalForm(request.POST)
        if weekly_goal_form.is_valid():
            selected_week = weekly_goal_form.cleaned_data['week_start']
            PodWeeklyGoal.objects.update_or_create(
                pod=pod,
                user=request.user,
                week_start=selected_week,
                defaults={
                    'goal': weekly_goal_form.cleaned_data['goal'],
                    'reflection': weekly_goal_form.cleaned_data['reflection'],
                },
            )
            messages.success(request, 'Your weekly goal and reflection were saved.')
            return redirect(
                f"{reverse('pod_community', args=[pod.pk])}?week={selected_week.isoformat()}"
            )
    elif request.method == 'POST' and 'update_prayer_request' in request.POST:
        prayer_request = get_object_or_404(
            PodPrayerRequest,
            pk=request.POST.get('update_prayer_request'),
            pod=pod,
        )
        if prayer_request.author_id != request.user.pk and not is_leader:
            return HttpResponseForbidden('Only the author or Pod leader can update this prayer request.')
        status = request.POST.get('status')
        if status not in dict(PodPrayerRequest.STATUS_CHOICES):
            messages.error(request, 'Choose a valid prayer request status.')
        else:
            prayer_request.status = status
            prayer_request.save(update_fields=['status', 'updated_at'])
            messages.success(request, 'The prayer request status was updated.')
            return redirect('pod_community', pod_id=pod.pk)

    prayer_requests = pod.prayer_requests.filter(
        Q(visibility='pod')
        | Q(author=request.user)
        | Q(pod__leader=request.user)
    ).select_related('author')
    my_weekly_goal = (
        PodWeeklyGoal.objects.filter(
            pod=pod,
            user=request.user,
            week_start=selected_week,
        ).first()
        if membership or is_leader else None
    )
    if request.method == 'GET':
        weekly_goal_form = PodWeeklyGoalForm(
            initial={
                'week_start': selected_week,
                'goal': my_weekly_goal.goal if my_weekly_goal else '',
                'reflection': my_weekly_goal.reflection if my_weekly_goal else '',
            },
        )
    weekly_goals = (
        pod.weekly_goals.filter(
            week_start=selected_week,
            user_id__in=pod.memberships.values_list('user_id', flat=True),
        ).select_related('user')
        if is_leader else []
    )
    return render(request, 'pods/community.html', {
        'pod': pod,
        'is_leader': is_leader,
        'can_manage': can_manage,
        'can_participate': can_participate,
        'announcements': pod.announcements.select_related('author').all(),
        'announcement_form': announcement_form,
        'prayer_requests': prayer_requests,
        'prayer_status_choices': PodPrayerRequest.STATUS_CHOICES,
        'prayer_request_form': prayer_request_form,
        'resources': pod.resources.select_related('created_by').all(),
        'resource_form': resource_form,
        'selected_week': selected_week,
        'previous_week': selected_week - timedelta(days=7),
        'next_week': selected_week + timedelta(days=7),
        'current_week': current_week,
        'my_weekly_goal': my_weekly_goal,
        'weekly_goal_form': weekly_goal_form,
        'weekly_goals': weekly_goals,
    })


def _notify_pod_meeting(meeting, actor, title_prefix='New Pod meeting'):
    """Notify active Pod members, leader, and mentors about a scheduled or updated Pod meeting."""
    pod = meeting.pod
    meeting_url = reverse('pod_meeting_detail', args=[pod.pk, meeting.pk])
    recipients = {
        member.user
        for member in pod.memberships.select_related('user').filter(
            user__is_active=True,
            meeting_reminders_enabled=True,
        )
    }
    if pod.leader.is_active:
        recipients.add(pod.leader)
    for assignment in pod.mentors.select_related('mentor').filter(mentor__is_active=True):
        recipients.add(assignment.mentor)

    link_note = ' Call link is available.' if meeting.meeting_url else ''
    when_text = formats.date_format(timezone.localtime(meeting.scheduled_at), 'DATETIME_FORMAT')
    for recipient in recipients:
        if actor is not None and recipient.pk == actor.pk:
            continue
        notify_user(
            recipient,
            f'{title_prefix}: {meeting.title}',
            f'{pod.name} · {when_text}.{link_note}',
            meeting_url,
        )


@login_required
def pod_meeting_detail_view(request, pod_id, meeting_id):
    pod = get_object_or_404(Pod, pk=pod_id)
    meeting = get_object_or_404(PodMeeting, pk=meeting_id, pod=pod)
    if not user_has_pod_access(request.user, pod):
        return HttpResponseForbidden('You do not have access to this Pod meeting.')
    if not pod.meetings_enabled:
        return HttpResponseForbidden('Meetings are disabled for this Pod.')

    is_leader = pod.leader_id == request.user.pk
    is_admin = request.user.is_staff or request.user.is_superuser
    can_manage = is_leader or is_admin
    can_edit_meeting = can_manage or meeting.created_by_id == request.user.pk
    can_participate = user_can_participate_in_pod(request.user, pod)
    members = list(pod.memberships.select_related('user').order_by('user__username'))
    attendance_records = {
        record.user_id: record
        for record in meeting.attendance_records.select_related('user')
    }
    for member in members:
        member.meeting_attendance = attendance_records.get(member.user_id)
    initial_present_members = [
        str(user_id)
        for user_id, record in attendance_records.items()
        if record.attended
    ]
    edit_meeting_form = PodMeetingForm(
        request.POST if 'update_meeting' in request.POST else None,
        initial={
            'title': meeting.title,
            'details': meeting.details,
            'scheduled_at': timezone.localtime(meeting.scheduled_at).strftime('%Y-%m-%dT%H:%M'),
            'meeting_url': meeting.meeting_url,
        },
    )
    follow_up_form = PodMeetingFollowUpForm(
        request.POST if 'save_follow_up' in request.POST else None,
        initial={'follow_up_notes': meeting.follow_up_notes},
    )
    attendance_form = PodMeetingAttendanceForm(
        request.POST if 'save_attendance' in request.POST else None,
        pod=pod,
        initial={'present_members': initial_present_members},
    )
    action_item_form = PodMeetingActionItemForm(
        request.POST if 'add_action_item' in request.POST else None,
        pod=pod,
    )
    comment_form = PodMeetingCommentForm(
        request.POST if 'add_meeting_comment' in request.POST else None,
    )

    if request.method == 'POST' and 'update_meeting' in request.POST:
        if not can_edit_meeting:
            return HttpResponseForbidden('Only Pod leaders or the meeting creator can edit this meeting.')
        if edit_meeting_form.is_valid():
            previous_url = meeting.meeting_url
            meeting.title = edit_meeting_form.cleaned_data['title']
            meeting.details = edit_meeting_form.cleaned_data['details']
            meeting.scheduled_at = edit_meeting_form.cleaned_data['scheduled_at']
            meeting.meeting_url = edit_meeting_form.cleaned_data['meeting_url']
            meeting.save(update_fields=['title', 'details', 'scheduled_at', 'meeting_url'])
            if meeting.meeting_url and meeting.meeting_url != previous_url:
                _notify_pod_meeting(meeting, request.user, title_prefix='Meeting call link updated')
            messages.success(request, 'Meeting details and call link were updated.')
            return redirect('pod_meeting_detail', pod_id=pod.pk, meeting_id=meeting.pk)
        messages.error(request, 'Please correct the errors in the meeting details below.')
    elif request.method == 'POST' and 'save_follow_up' in request.POST:
        if not can_manage:
            return HttpResponseForbidden('Only Pod leaders can edit meeting follow-up notes.')
        if follow_up_form.is_valid():
            meeting.follow_up_notes = follow_up_form.cleaned_data['follow_up_notes']
            meeting.save(update_fields=['follow_up_notes'])
            messages.success(request, 'Meeting notes were saved.')
            return redirect('pod_meeting_detail', pod_id=pod.pk, meeting_id=meeting.pk)
    elif request.method == 'POST' and 'save_attendance' in request.POST:
        if not can_manage:
            return HttpResponseForbidden('Only Pod leaders can record meeting attendance.')
        if attendance_form.is_valid():
            present_user_ids = {
                user.pk for user in attendance_form.cleaned_data['present_members']
            }
            with transaction.atomic():
                for membership in members:
                    PodMeetingAttendance.objects.update_or_create(
                        meeting=meeting,
                        user=membership.user,
                        defaults={
                            'attended': membership.user_id in present_user_ids,
                            'marked_by': request.user,
                        },
                    )
            messages.success(request, 'Meeting attendance was saved.')
            return redirect('pod_meeting_detail', pod_id=pod.pk, meeting_id=meeting.pk)
    elif request.method == 'POST' and 'add_action_item' in request.POST:
        if not can_manage:
            return HttpResponseForbidden('Only Pod leaders can assign meeting follow-up actions.')
        if action_item_form.is_valid():
            PodMeetingActionItem.objects.create(
                meeting=meeting,
                created_by=request.user,
                **action_item_form.cleaned_data,
            )
            messages.success(request, 'Follow-up action assigned.')
            return redirect('pod_meeting_detail', pod_id=pod.pk, meeting_id=meeting.pk)
    elif request.method == 'POST' and 'toggle_action_item' in request.POST:
        action_item = get_object_or_404(
            PodMeetingActionItem,
            pk=request.POST.get('toggle_action_item'),
            meeting=meeting,
        )
        if action_item.assigned_to_id != request.user.pk and not can_manage:
            return HttpResponseForbidden('Only the assignee or Pod leader can update this action.')
        action_item.is_complete = not action_item.is_complete
        action_item.save(update_fields=['is_complete'])
        return redirect('pod_meeting_detail', pod_id=pod.pk, meeting_id=meeting.pk)
    elif request.method == 'POST' and 'add_meeting_comment' in request.POST:
        if not can_participate:
            return HttpResponseForbidden('Only Pod participants can comment on this meeting.')
        if comment_form.is_valid():
            PodMeetingComment.objects.create(
                meeting=meeting,
                author=request.user,
                body=comment_form.cleaned_data['body'],
            )
            if meeting.created_by_id != request.user.pk:
                member = PodMember.objects.filter(
                    pod=pod,
                    user=meeting.created_by,
                    discussion_notifications_enabled=True,
                ).first()
                if member:
                    notify_user(
                        meeting.created_by,
                        f'New comment on {meeting.title}',
                        f'{request.user.get_username()} commented on the meeting.',
                        reverse('pod_meeting_detail', args=[pod.pk, meeting.pk]),
                    )
            messages.success(request, 'Your meeting comment was posted.')
            return redirect('pod_meeting_detail', pod_id=pod.pk, meeting_id=meeting.pk)

    return render(request, 'pods/meeting_detail.html', {
        'pod': pod,
        'meeting': meeting,
        'is_leader': is_leader,
        'can_manage': can_manage,
        'can_edit_meeting': can_edit_meeting,
        'can_participate': can_participate,
        'members': members,
        'attendance_records': attendance_records,
        'edit_meeting_form': edit_meeting_form,
        'follow_up_form': follow_up_form,
        'attendance_form': attendance_form,
        'action_item_form': action_item_form,
        'comment_form': comment_form,
        'action_items': meeting.action_items.select_related('assigned_to', 'created_by').all(),
        'meeting_comments': meeting.comments.select_related('author').all(),
    })


@login_required
def pod_book_file_view(request, pod_id, book_id):
    book = get_object_or_404(PodBook, pk=book_id, pod_id=pod_id)
    if not user_has_pod_access(request.user, book.pod):
        return HttpResponseForbidden('You do not have permission to access this Pod book.')
    if not book.pod.book_club_enabled:
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')
    if (
        not book.document
        or not book.document.storage.exists(book.document.name)
    ):
        raise Http404('The original book file is not available. Ask a Pod leader to re-upload it.')
    return FileResponse(
        book.document.open('rb'),
        as_attachment=True,
        filename=Path(book.document.name).name,
    )


@login_required
@require_POST
def pod_book_delete_view(request, pod_id, book_id):
    pod = get_object_or_404(Pod, pk=pod_id)
    if pod.leader_id != request.user.pk:
        return HttpResponseForbidden('Only this Pod leader can delete their uploaded book.')

    book = get_object_or_404(
        PodBook,
        pk=book_id,
        pod=pod,
        is_current=True,
    )
    if book.assigned_by_id != request.user.pk:
        return HttpResponseForbidden('You can only delete a book you uploaded.')

    if request.POST.get('confirm_action') != 'yes':
        return render_confirmation(
            request,
            title=f'Delete "{book.title}"?',
            message=(
                'This permanently deletes the book, its reading schedule, completion '
                'progress, weekly reviews, and review comments. This action cannot be undone.'
            ),
            confirm_label='Delete book permanently',
            cancel_url=reverse('pod_detail', args=[pod.pk]),
        )

    files = {
        field.name: field.storage
        for field in (book.document, book.reader_pdf)
        if field
    }
    book_title = book.title
    with transaction.atomic():
        book.delete()

    for name, storage in files.items():
        if not PodBook.objects.filter(Q(document=name) | Q(reader_pdf=name)).exists():
            storage.delete(name)

    messages.success(request, f"'{book_title}' and its reading data were deleted.")
    return redirect('pod_detail', pod_id=pod.pk)


def _ensure_book_reader(book):
    reader_is_available = (
        bool(book.reader_pdf)
        and book.reader_pdf.storage.exists(book.reader_pdf.name)
    )
    if reader_is_available and book.sections.exists():
        return

    source_file = book.reader_pdf if reader_is_available else book.document
    if (
        not source_file
        or not source_file.storage.exists(source_file.name)
    ):
        raise PodBookDocumentError(
            'The uploaded book file is missing from storage. Re-upload the book to restore reading.'
        )

    try:
        source_file.open('rb')
    except OSError as error:
        raise PodBookDocumentError(
            'The uploaded book file could not be opened. Re-upload the book to restore reading.'
        ) from error
    try:
        pdf_content, section_plan = prepare_book_document(
            source_file,
            book.duration_weeks,
        )
    finally:
        source_file.close()

    with transaction.atomic():
        locked_book = PodBook.objects.select_for_update().get(pk=book.pk)
        reader_is_available = (
            bool(locked_book.reader_pdf)
            and locked_book.reader_pdf.storage.exists(locked_book.reader_pdf.name)
        )
        if not reader_is_available:
            if Path(locked_book.document.name).suffix.lower() == '.pdf':
                locked_book.reader_pdf.name = locked_book.document.name
                locked_book.save(update_fields=['reader_pdf'])
            else:
                reader_name = (
                    f'{slugify(locked_book.title) or "pod-book"}-'
                    f'{uuid.uuid4().hex}.pdf'
                )
                locked_book.reader_pdf.save(
                    reader_name,
                    ContentFile(pdf_content),
                    save=True,
                )
        if not locked_book.sections.exists():
            PodBookSection.objects.bulk_create([
                PodBookSection(book=locked_book, **section)
                for section in section_plan
            ])
        book.reader_pdf = locked_book.reader_pdf
        book.refresh_from_db()


_BYTE_RANGE_RE = re.compile(r'^bytes=(\d*)-(\d*)$')


def _parse_byte_range(range_header, file_size):
    """Parse a single HTTP byte range header into (start, end), or None if invalid."""
    match = _BYTE_RANGE_RE.match(range_header.strip())
    if not match or file_size <= 0:
        return None
    start_str, end_str = match.groups()
    if not start_str:
        return None
    start = int(start_str)
    end = int(end_str) if end_str else file_size - 1
    if start < 0 or end < start or start >= file_size:
        return None
    return start, min(end, file_size - 1)


def _get_file_size(file_handle):
    try:
        return os.fstat(file_handle.fileno()).st_size
    except (OSError, ValueError, AttributeError):
        current_pos = file_handle.tell()
        file_handle.seek(0, os.SEEK_END)
        size = file_handle.tell()
        file_handle.seek(current_pos)
        return size


def _build_pdf_response(request, file_handle, filename, etag, is_sliced):
    """Build a cacheable PDF response with optional HTTP 206 Range streaming."""
    file_size = _get_file_size(file_handle)
    cache_control = 'private, max-age=86400'
    sliced_flag = '1' if is_sliced else '0'
    range_header = request.META.get('HTTP_RANGE', '').strip()

    if range_header:
        parsed_range = _parse_byte_range(range_header, file_size)
        if parsed_range is None:
            file_handle.close()
            response = HttpResponse(status=416)
            response['Content-Range'] = f'bytes */{file_size}'
            response['Accept-Ranges'] = 'bytes'
            response['ETag'] = etag
            response['Cache-Control'] = cache_control
            response['X-Book-Section-Sliced'] = sliced_flag
            return response

        start, end = parsed_range
        length = end - start + 1
        try:
            file_handle.seek(start)
            chunk = file_handle.read(length)
        finally:
            file_handle.close()

        response = HttpResponse(chunk, status=206, content_type='application/pdf')
        response['Content-Range'] = f'bytes {start}-{end}/{file_size}'
        response['Content-Length'] = str(len(chunk))
        response['Content-Disposition'] = f'inline; filename="{filename}"'
        response['Accept-Ranges'] = 'bytes'
        response['ETag'] = etag
        response['Cache-Control'] = cache_control
        response['X-Book-Section-Sliced'] = sliced_flag
        return response

    response = FileResponse(
        file_handle,
        as_attachment=False,
        filename=filename,
        content_type='application/pdf',
    )
    response['Content-Length'] = str(file_size)
    response['Accept-Ranges'] = 'bytes'
    response['ETag'] = etag
    response['Cache-Control'] = cache_control
    response['X-Book-Section-Sliced'] = sliced_flag
    return response


@login_required
def pod_book_read_view(request, pod_id, book_id):
    book = get_object_or_404(
        PodBook,
        pk=book_id,
        pod_id=pod_id,
        is_current=True,
    )
    if not user_has_pod_access(request.user, book.pod):
        return HttpResponseForbidden('You do not have permission to read this Pod book.')
    if not book.pod.book_club_enabled:
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')

    try:
        _ensure_book_reader(book)
    except PodBookDocumentError as error:
        messages.error(request, f'This book could not be prepared for reading: {error}')
        return redirect('pod_detail', pod_id=pod_id)

    requested_week = request.GET.get('week', '1')
    if not requested_week.isdecimal():
        raise Http404('That reading week does not exist.')
    section = get_object_or_404(
        PodBookSection.objects.filter(book=book),
        week_number=int(requested_week),
    )
    progress_by_section = {
        progress.section_id: progress
        for progress in PodBookSectionProgress.objects.filter(
            section__book=book,
            user=request.user,
        )
    }
    sections = list(book.sections.all())
    total_pages = max((item.end_page for item in sections), default=section.end_page)
    completed_count = sum(section_item.pk in progress_by_section for section_item in sections)
    progress_percent = completed_count * 100 // len(sections) if sections else 0
    week_sections = [
        {
            'section': section_item,
            'is_complete': section_item.pk in progress_by_section,
            'title_is_page_range': (
                section_item.title
                == f'Pages {section_item.start_page}-{section_item.end_page}'
            ),
        }
        for section_item in sections
    ]
    return render(request, 'pods/book_reader.html', {
        'pod': book.pod,
        'book': book,
        'section': section,
        'total_pages': total_pages,
        'week_sections': week_sections,
        'is_complete': section.pk in progress_by_section,
        'section_title_is_page_range': (
            section.title == f'Pages {section.start_page}-{section.end_page}'
        ),
        'progress_percent': progress_percent,
        'can_review_book': user_can_participate_in_pod(request.user, book.pod),
        'reader_file_url': (
            f"{reverse('pod_book_read_file', args=[book.pod_id, book.pk])}"
            f"?week={section.week_number}"
        ),
    })


@login_required
def pod_book_read_file_view(request, pod_id, book_id):
    book = get_object_or_404(
        PodBook,
        pk=book_id,
        pod_id=pod_id,
        is_current=True,
    )
    if not user_has_pod_access(request.user, book.pod):
        return HttpResponseForbidden('You do not have permission to read this Pod book.')
    if not book.pod.book_club_enabled:
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')
    try:
        _ensure_book_reader(book)
    except PodBookDocumentError as error:
        return HttpResponseNotFound(str(error))
    if not book.reader_pdf:
        return HttpResponseNotFound('The in-browser book reader is not prepared yet.')

    week_param = request.GET.get('week', '').strip()
    if week_param:
        if not week_param.isdecimal():
            raise Http404('That reading week does not exist.')
        section = get_object_or_404(
            PodBookSection.objects.filter(book=book),
            week_number=int(week_param),
        )
        etag_seed = (
            f'{book.pk}:{book.reader_pdf.name}:w{section.week_number}:'
            f'{section.start_page}-{section.end_page}'
        )
    else:
        section = None
        etag_seed = f'{book.pk}:{book.reader_pdf.name}:full'

    etag = f'"{hashlib.sha256(etag_seed.encode("utf-8")).hexdigest()[:24]}"'
    if_none_match = request.META.get('HTTP_IF_NONE_MATCH', '').strip()
    if if_none_match:
        candidates = [item.strip() for item in if_none_match.split(',')]
        if etag in candidates or '*' in candidates:
            response = HttpResponseNotModified()
            response['ETag'] = etag
            response['Cache-Control'] = 'private, max-age=86400'
            return response

    base_filename = Path(book.reader_pdf.name).name
    if section is not None:
        cache_key = f'{book.pk}:{book.reader_pdf.name}'
        section_path = get_cached_section_pdf_path(
            cache_key,
            section.start_page,
            section.end_page,
        )
        if section_path is None:
            with book.reader_pdf.open('rb') as source_handle:
                section_path = get_or_create_section_pdf_path(
                    source_handle,
                    cache_key,
                    section.start_page,
                    section.end_page,
                )
        if section_path is not None:
            return _build_pdf_response(
                request,
                open(section_path, 'rb'),
                f'week-{section.week_number}-{base_filename}',
                etag,
                is_sliced=True,
            )

    return _build_pdf_response(
        request,
        book.reader_pdf.open('rb'),
        base_filename,
        etag,
        is_sliced=False,
    )


@login_required
@require_POST
def pod_book_section_progress_view(request, pod_id, book_id, section_id):
    book = get_object_or_404(
        PodBook,
        pk=book_id,
        pod_id=pod_id,
        is_current=True,
    )
    if not user_has_pod_access(request.user, book.pod):
        return HttpResponseForbidden('You do not have permission to update this Pod book.')
    if not book.pod.book_club_enabled:
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')
    if not user_can_participate_in_pod(request.user, book.pod):
        return HttpResponseForbidden('Only Pod participants can update reading progress.')

    section = get_object_or_404(PodBookSection, pk=section_id, book=book)
    if 'mark_incomplete' in request.POST:
        PodBookSectionProgress.objects.filter(
            section=section,
            user=request.user,
        ).delete()
        messages.info(request, 'Reading progress updated.')
    else:
        PodBookSectionProgress.objects.get_or_create(
            section=section,
            user=request.user,
        )
        messages.success(request, 'Section marked as read.')

    return redirect(
        f"{reverse('pod_book_read', args=[pod_id, book.pk])}?week={section.week_number}"
    )


@login_required
@require_POST
def pod_book_review_comment_view(request, pod_id, book_id, review_id):
    book = get_object_or_404(
        PodBook,
        pk=book_id,
        pod_id=pod_id,
        is_current=True,
    )
    if not user_has_pod_access(request.user, book.pod):
        return HttpResponseForbidden('You do not have permission to access this Pod book.')
    if not book.pod.book_club_enabled:
        return HttpResponseForbidden('The book club feature is disabled for this Pod.')
    if not user_can_participate_in_pod(request.user, book.pod):
        return HttpResponseForbidden('Only Pod participants can comment on book reviews.')

    review = get_object_or_404(PodBookReview, pk=review_id, book=book)
    form = PodBookReviewCommentForm(request.POST)
    if form.is_valid():
        parent = None
        parent_id = form.cleaned_data['parent_id']
        if parent_id:
            parent = get_object_or_404(
                PodBookReviewComment,
                pk=parent_id,
                review=review,
            )
        PodBookReviewComment.objects.create(
            review=review,
            parent=parent,
            author=request.user,
            body=form.cleaned_data['body'],
        )
        messages.success(request, 'Your comment was added to the book review.')
    else:
        messages.error(request, 'Enter a comment before submitting.')

    return redirect(f"{reverse('pod_detail', args=[pod_id])}#book-review-{review.pk}")


@login_required
@require_POST
def pod_delete_view(request, pod_id):
    if not (request.user.is_staff or request.user.is_superuser):
        return HttpResponseForbidden('Only admins can delete Pods.')

    pod = get_object_or_404(Pod, pk=pod_id)
    if request.POST.get('confirm_action') != 'yes':
        return render_confirmation(
            request,
            title=f'Delete "{pod.name}"?',
            message='This permanently removes the Pod, its members, books, reviews, courses, lessons, chat, meetings, and related progress. This action cannot be undone.',
            confirm_label='Delete Pod permanently',
            cancel_url=reverse('pod_detail', args=[pod.pk]),
        )

    files = {}
    pod_lessons = Lesson.objects.filter(
        Q(pod=pod) | Q(module__course__pod=pod)
    ).distinct()
    for lesson in pod_lessons:
        for field in (lesson.audio_file, lesson.pdf_resource, lesson.exercise_resource):
            if field:
                files[field.name] = field.storage
    for book in pod.reading_books.all():
        for field in (book.document, book.reader_pdf):
            if field:
                files[field.name] = field.storage

    pod_name = pod.name
    with transaction.atomic():
        pod_lessons.delete()
        pod.delete()

    for name, storage in files.items():
        lesson_references_file = Lesson.objects.filter(
            Q(audio_file=name) | Q(pdf_resource=name) | Q(exercise_resource=name)
        ).exists()
        book_references_file = PodBook.objects.filter(
            Q(document=name) | Q(reader_pdf=name)
        ).exists()
        if not lesson_references_file and not book_references_file:
            storage.delete(name)

    messages.success(request, f"Pod '{pod_name}' and its associated data were deleted.")
    return redirect('pod_list')


@login_required
def launch_apprentice_pod_view(request):
    """
    Allows a mentor to appoint an apprentice and launch a new branch Pod for them,
    automatically setting up ApprenticeOversight.
    """
    is_admin = request.user.is_staff or request.user.is_superuser
    if not is_admin and request.user.role != 'mentor':
        return HttpResponseForbidden('Only mentors and admins can create apprentice Pods.')

    if request.method == 'POST':
        form = LaunchApprenticePodForm(request.POST, leader=request.user)
        if form.is_valid():
            apprentice_user = form.cleaned_data['apprentice']
            new_pod_name = form.cleaned_data['new_pod_name']
            new_pod_desc = form.cleaned_data['new_pod_description']

            if apprentice_user == request.user:
                messages.error(request, "You cannot appoint yourself as an apprentice.")
                return redirect('launch_apprentice_pod')

            if not PodMember.objects.filter(pod__leader=request.user, user=apprentice_user).exists():
                messages.error(request, "You can only appoint disciples from a pod you lead.")
                return redirect('launch_apprentice_pod')

            # 1. Create new Pod with apprentice as primary leader
            new_pod = Pod.objects.create(
                name=new_pod_name,
                description=new_pod_desc,
                leader=apprentice_user,
                created_by=request.user,
                status='active',
                **{
                    field_name: form.cleaned_data[field_name]
                    for field_name in POD_FEATURE_FIELD_NAMES
                },
            )

            # 2. Set apprentice as LEADER in the new pod
            PodMember.objects.create(pod=new_pod, user=apprentice_user, role='LEADER')

            # 3. Create ApprenticeOversight link for current mentor
            ApprenticeOversight.objects.create(
                mentor=request.user,
                apprentice_pod=new_pod
            )

            # 4. Update apprentice role in mentor's pod to 'APPRENTICE' if not already set
            PodMember.objects.filter(user=apprentice_user, pod__leader=request.user).update(role='APPRENTICE')

            notify_user(request.user, 'Apprentice pod launched', f"You launched '{new_pod.name}' and now oversee {apprentice_user.username}.", '/pods/')
            notify_user(apprentice_user, 'Leadership assigned', f"You were appointed leader of '{new_pod.name}' and now have a mentor oversight relationship.", '/pods/')

            messages.success(
                request, 
                f"Successfully launched Pod '{new_pod.name}' led by {apprentice_user.username}! You have oversight."
            )
            return redirect('pod_list')
    else:
        form = LaunchApprenticePodForm(leader=request.user)

    return render(request, 'pods/launch_apprentice.html', {'form': form})
