# multiplication-dashboard

## Curriculum assistant

Lesson upload remains available without AI. Lesson editors can run a section check and optionally request draft summaries and discussion questions from an AI provider. AI suggestions are not saved until an editor reviews and applies them. Set `AI_PROVIDER` in `.env` to `gemini`, `openrouter`, or `deepseek`. Docker Compose defaults to Gemini; all provider keys remain in `.env` and must not be committed.

### Ollama

The Docker Compose setup uses the `qwen2.5:1.5b` model by default. Set `AI_PROVIDER=ollama` in `.env`, then start the services and download the model once:

```powershell
docker compose --profile local-ai up -d --build
docker compose exec ollama ollama pull qwen2.5:1.5b
```

The optional `local-ai` profile starts Ollama. The model is stored in the `ollama_data` volume. Pulling it requires an internet connection and disk space; inference runs on the host allocated to Docker, so there is no AI API charge but it still uses memory, CPU/GPU, and electricity. If it is stopped or the model is missing, section checks and normal lesson uploads continue to work and AI suggestions are unavailable.

To use another Ollama model, set `OLLAMA_MODEL` in the environment and pull that model in the Ollama container. Outside Docker Compose, configure `OLLAMA_BASE_URL` and `OLLAMA_MODEL` for Django; leave `OLLAMA_BASE_URL` empty to disable Ollama requests.

### Gemini

Set these values in `.env` to use Google's Gemini API:

```text
AI_PROVIDER=gemini
GEMINI_API_KEY=your_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
```

Create an API key in [Google AI Studio](https://aistudio.google.com/apikey). Keep it secret and out of source control. The model can be changed with `GEMINI_MODEL`; check Google's [model and pricing information](https://ai.google.dev/gemini-api/docs/pricing) for current availability and free-tier limits. Requests send lesson text to Google's API, and free-tier data handling may differ from paid-tier handling.

### OpenRouter

Set these values in `.env` to use [OpenRouter](https://openrouter.ai/keys):

```text
AI_PROVIDER=openrouter
OPENROUTER_API_KEY=your_api_key
OPENROUTER_MODEL=provider/model-name
```

Use the model identifier shown in your OpenRouter account. The API base defaults to `https://openrouter.ai/api/v1`; optional `OPENROUTER_SITE_URL` and `OPENROUTER_APP_NAME` values provide OpenRouter's application attribution headers.

### DeepSeek

Set these values in `.env` to use [DeepSeek](https://platform.deepseek.com/):

```text
AI_PROVIDER=deepseek
DEEPSEEK_API_KEY=your_api_key
DEEPSEEK_MODEL=deepseek-chat
```

The API base defaults to `https://api.deepseek.com`.

Changing `AI_PROVIDER` switches both lesson assistance and AI course generation. For the hosted providers, lesson text is sent to the selected provider for processing; use the provider's current privacy, retention, and pricing terms when deciding what to submit. Restart the web service after changing `.env` (for example, `docker compose up -d --build web`).

## Courses and learner progress

Admins and pod leaders can create courses from **Curriculum**, then add ordered modules. Upload lessons and select their module to include them in the course. Course managers can set up one multiple-choice quiz per module and choose a passing score. From a lesson, its manager can also set a scored multiple-choice exercise and upload an optional PDF worksheet; learners can retake exercises and see their latest score. Learners open a course, complete lessons in order, and pass each configured module quiz; progress is saved per learner and a printable completion certificate becomes available when the course requirements are met.

Use **Create Progressive Course** to name a course, choose its audience, and select up to 24 unassigned lessons (up to 20,000 combined content characters). The configured AI provider organizes them into an ordered progression of up to 12 modules, with learning objectives, step-by-step guidance, and multiple-choice quizzes for every module. Courses are published immediately, so managers should review the result afterward. The original lesson text is not rewritten. Apply database changes with `python manage.py migrate` during deployment.

## Community Q&A

The public Community Q&A board is available at `/questions/` and is linked from the dashboard and site navigation. Visitors can post questions and browse questions and replies; only signed-in users can reply. Authors can choose whether to display their name, and signed-in users can choose anonymity separately for each reply. Questions and replies are public, so users should not include private information. Signed-in users can report content, and staff can review reports and hide content in Django admin at `/django-admin/`.

## Pod access and administration

New users can select Mentor or Mentee during signup; both roles sign in through the same login page. Only Mentors and admins can create Pods (admins retain an override). When creating a Pod, its creator chooses whether to enable group chat, private member-to-leader chat, meetings, book club/reviews, daily prayer/devotional check-ins, and the Pod learning space (announcements, prayer requests, weekly goals, and resources); all optional features start disabled. The creating Mentor or an admin can change feature settings later. Disabling a feature hides and blocks access to it without deleting its saved content. Pod-scoped courses and lessons remain available to members and are not part of these feature switches. Mentors can also add standalone lessons to their Pods from Curriculum and use **Teach this** on master lessons to copy them into a Pod.

The creating Mentor, a Mentor leading the Pod, or an admin can share the Pod's reusable access code from its detail page. Signed-in users can enter the code from the Pods page to join as members; authorized Mentors and admins can rotate the code to invalidate the previous one. When enabled, private Pod chat is visible only to the member and the Pod leader, while group chat is shared with all participants. Unread group and private chat messages generate in-app notifications and badges on the Pods navigation link and relevant private-chat links; opening the matching chat marks those notifications as read. These notifications respect each member's discussion notification preference. When daily check-ins are enabled, members select a past or current date on the calendar and record prayer hours/minutes and devotional study notes; they can update their own entry for that date. Members see only their own entries, while the Pod leader can review each member's submitted check-in for a selected date. Disabling the feature hides the calendar but retains saved check-ins. Only admins can delete a Pod. Deleting a Pod permanently removes its memberships, chat, meetings, book assignments, courses, lessons, and related progress.

Pod leaders can assign a PDF or Word book to their Pod and set a reading schedule of up to 52 weeks. Pod participants can download the book, see who is on track or behind, and submit or update one review for each available week. Members, leaders, and participating mentors can comment on reviews and reply in threads. Assigning a new book starts a new schedule while retaining the previous assignment and its reviews. Pod-scoped courses and their lessons are available to Pod members from Curriculum, even before the course is published globally.

Pod book originals and generated reader PDFs can use a private Google Drive folder instead of Render's ephemeral filesystem. Create a Google Cloud project, enable the Google Drive API, configure the OAuth consent screen, and create an OAuth client of type **Desktop app**. Add the Google account that owns the books as a test user while setting up the consent screen. Download its client JSON, then run:

```powershell
python manage.py authorize_google_drive "C:\path\to\client_secret.json"
```

Authorize the app in the browser that opens. The command creates a private `Multiply Pod Books` folder and writes the four required settings to `.google-drive.env`. Copy those settings into the Render web service environment and also set `GOOGLE_DRIVE_REQUIRED=True`, then delete the local `.google-drive.env` file. Never commit or share the OAuth client JSON or these environment values. Publish the OAuth consent screen to **Production** after setup; external apps left in Testing can have refresh tokens expire after seven days.

After deploying the Drive storage code with those settings present, migrate existing book files that still exist locally with `python manage.py migrate_pod_books_to_drive`. Use `--dry-run` first to see which files are available. Files already lost from ephemeral storage must be re-uploaded; the database cannot reconstruct them. Google Drive is configured only for Pod book files; other app uploads still use local media storage.

The **Pod learning space** supports leader announcements, prayer requests that can be shared with the Pod or kept between the author and leader, member-only/leader-visible weekly goals and reflections, and leader-managed links or study notes. Meeting pages include leader-recorded attendance, follow-up notes and assigned actions, plus Pod-visible comments; Pod lessons also support member discussion. Members can manage their in-app reminder preferences per Pod. Schedule `python manage.py send_pod_reminders` hourly at minute 0 in UTC to send meeting reminders during the 24 hours before a meeting and daily check-in prompts at 20:00 UTC. Reminder deliveries are deduplicated, so rerunning the command does not send duplicate reminders for the same meeting or day.

## Account recovery email

New accounts remain inactive until the user verifies their email. The verification link activates the account, and the login page includes a password-reset flow. The landing page includes a signup-recovery form that matches the submitted username and email against an existing account. Matching inactive accounts appear in Django Admin under **Signup recovery requests**; an admin can approve a selected request to activate the account. If there is no match, the user receives signup instructions by email, and the request remains visible in Admin. Scheduling a Pod meeting emails its active members, leader, and assigned mentors individually; recipients without an email address are skipped. In local development, emails go to the Django console unless a provider is configured. Production can send through Brevo's HTTPS API, which is recommended when the host restricts outbound SMTP. Password-reset and other Django emails use the same configured backend.

To use Brevo's API, create a v3 API key (not an SMTP key), add and verify a sender in Brevo, and configure the deployment environment:

```text
EMAIL_BACKEND=anymail.backends.brevo.EmailBackend
BREVO_API_KEY=your-brevo-v3-api-key
DEFAULT_FROM_EMAIL=your-verified-sender@example.com
EMAIL_API_TIMEOUT=15
```

The sender address must exactly match a sender verified in Brevo. Set these values in the hosting provider's environment settings, never commit the API key, and redeploy after changing them. The API key is separate from the SMTP key. In Brevo, check the transactional email logs and the recipient's spam folder when testing delivery. `EMAIL_API_TIMEOUT` bounds the time Django waits for the API request.

If using SMTP instead, configure Django's standard `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, and `EMAIL_USE_TLS` settings. Some hosts restrict outbound SMTP; an API-based email backend avoids those SMTP ports.