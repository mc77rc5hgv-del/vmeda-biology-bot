# Administrative media broadcasts

Open `/admin` → «Анонсы» → «Создать рассылку с кнопками».
Send text, a photo/video with its caption, or a Telegram album with up to ten
photos and videos. Review the content and choose «Всем пользователям» (default)
or «Без действующей подписки». The check mark and recipient count update in place.
Only pressing «Отправить» starts delivery. Preset announcements use the same controls.
Trials and referral access alone do not count as subscriptions. The bot checks
subscriptions again on confirmation and before delivery, including retries.
Changing the audience only filters recipients. Any promotion activated by the
announcement still follows its existing pricing rules.

`/broadcast` starts the same composer; `/broadcast text` or a command in a
photo/video caption opens a preview directly. Replying with `/broadcast` to a
single message copies that message; an additional command argument replaces its
caption. For an album, forward/send all its parts to the composer rather than
replying to a single part (Telegram does not expose the other parts through that
reply).

Captions preserve Telegram HTML formatting and must fit 1024 UTF-16 units;
text messages fit 4096. Media use existing Telegram file IDs. Photos and videos
are sent with their captions; mixed media are sent through `sendMediaGroup`.
Telegram albums cannot carry an inline keyboard, so preview controls follow in
a separate administrator message. Recipients receive only the content.

Only full administrators can compose custom broadcasts. Payment administrators
can select recipients and confirm the presets available to them. Draft tokens are bound
to their administrator; stale/duplicate confirmation cannot start another job.
Only one custom broadcast runs at a time. `/admin` cancels an unsent draft.
Delivery respects a per-media delay and Telegram RetryAfter. Other failed
deliveries are counted without deleting users or retrying ambiguous failures.
Completion increments the existing broadcast counter; all other statistics are
preserved. Drafts and running jobs are in memory. Avoid deploying during delivery.
Confirmed campaigns keep their recipient list, filter and delivery checkpoints in
the journal for resumption from «Отчёты о рассылках». Only an administrator starts
an actual broadcast. Tests use mocked Telegram delivery.
