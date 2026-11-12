# Browser and keyboard use

Use a current Chromium, Firefox or Safari/WebKit browser with verified HTTPS,
JavaScript, Web Crypto and native JSON number-source support. Older engines
that cannot validate numeric input stop with an unsupported-browser explanation;
they do not display rounded archive sizes. Browser-native sign-in and certificate
trust belong to your browser profile. Never dismiss a certificate warning to
reach the interface. See [sign-in and startup](README.md).

The interface uses local system fonts and respects **Reduce motion** in the
operating system or browser. External fonts and README media are not loaded.
Normal browser zoom and text selection remain available. Database Library
configuration and Jobs do not require local storage, IndexedDB or an imported
original handle. A fresh browser reads saved entries and jobs from the server;
unsaved drafts and pending request context remain private to the document. On narrow screens,
**Open navigation** opens the workspace menu; **Close navigation** returns to the
page. Wide tables have a labelled scroll area so their controls remain reachable.
Repository captions and small evidence text use the same readable foreground as
other secondary text; captions still describe the evidence's loaded scope.
Primary repository actions retain a dark background and readable text when
hovered. **Session and interface** keeps session/software controls in a compact disclosure; their
connection, recovery and update-required notices remain visible when relevant.
Opening it does not reconnect, refresh versions or discard a draft.

## Navigate without a pointer

Use Tab and Shift+Tab to move between controls. The first **Skip to content**
link bypasses the navigation. Focus has a visible outline. Activate buttons with
Enter or Space and links with Enter. A disabled action remains unavailable until
its displayed prerequisites are satisfied; keyboard use grants no extra authority.

Library disclosure summaries open and close with Enter or Space. Collapsing
filters preserves unsubmitted text and the applied query without requests.
The applied-filter summary remains visible; unsubmitted edits are labelled
separately. Invalid hidden fields reveal their group and receive correction
focus when Apply is attempted. Focus stays outside a closed group. Wide Library
tables retain their labelled, keyboard-focusable horizontal scroll area.

Filter choice lists support arrow keys and Home/End. Enter chooses
the active option, Escape closes the list, and Tab leaves it. Repository evidence
tabs use Left/Right arrows and Home/End. Headings, table headers, field labels,
status updates and errors describe the current loaded scope.

In the saved **Library**, move between repository fields and tags with Tab.
**Save** stores configuration; **Save and sync** saves first and requests a job
for that saved version. **Sync** on a saved row uses its current displayed
version. These buttons are separate deliberate actions. **Read current version**
shows a comparison without replacing your draft. Choose **Use current version**
or **Keep draft on current version** only after reviewing it. A conflict or
unverified response keeps the draft visible; it does not silently resubmit.

In **Jobs**, each public job ID is a link to the same server job. Use **Refresh
jobs** and the labelled previous/next page controls for bounded history. **Cancel**
requests cooperative cancellation; **Cancellation requested** is not final
confirmation. **Retry failed** requests a new child using the source job's frozen
versions and revisions. **Check server state** performs the original request's
GET after an uncertain response, without replaying its POST. State changes use
status announcements; failures use alerts. Keyboard activation changes no
authorization or outcome guarantees.

The legacy compatibility view groups explanations under **Selected job effects**
and **Host controls**. The keyboard-focusable **Sanitized README source** group
contains the exact escaped presentation text for the selected publication.

Leaving a dirty Library entry, Settings policy, legacy configuration or
Administration form opens a confirmation dialog.
Tab and Shift+Tab stay within the dialog. Escape or the keep-editing action
returns to the form; the discard action leaves it. Read the review before the
separate Apply/submit confirmation. Validation errors do not submit an effect.

In the legacy configuration editor, **Reload installed configuration** opens a separate
decision when prepared or raw form edits are unsaved. **Keep editing** receives
initial focus; Escape cancels without a request. Tab stays within the dialog,
and cancellation returns focus to Reload. **Reload and replace draft** retains
visible edits while the read runs and replaces them only after success. A failed
same-authority read returns to editing without restoring old preview readiness.
Changing the draft or authenticated session dismisses an outdated decision.

Your browser also asks before closing or reloading a dirty form. Choosing Stay
keeps its draft and reads usable. Leaving ends that document's active reads;
returning through browser history revalidates the current workspace. Submitted
jobs keep running independently, and history navigation never resubmits them.

For a large [manifest table](repository-details.md#inspect-files-within-the-read-budget), focus its
scroll area and use Up/Down, Page Up/Down or Home/End. **File number** and **Go to
file** reach an exact row. **Inspect metadata** focuses its complete path and
evidence below the window; **Return to selected file** restores the row control.
Each inspect button announces **Inspect metadata** and its loaded file number;
the row header and selected evidence retain the full path.
The table reports actual row positions even though most rows are not mounted.
Scrolling and inspecting metadata fetch no payload file.

## Work within bounded reads

Saved **Library** entries and **Jobs** history load explicit server pages.
**Cached content** retains the indexed [archive Library](library.md#page-and-bookmark-a-bounded-read)
and its bounded filters and publication evidence; it does not become the editable
configuration authority. No loaded page establishes a complete archive or job
history audit. The cached Library loads explicit pages, not the entire archive. Filters describe server scope; loaded rows and metadata
coverage remain separate. Select fewer rows or narrow the scope when a read is
too large. A smaller file-table window does not shrink the complete manifest
response or its validation cost. An oversized, unsafe or exhausted response is a
visible refusal, never a shortened successful manifest.
Byte, structural-token and path-validation limits are independent. A manifest
can fit the byte limit and still exceed another bound. A smaller table page does
not make that artifact valid; preserve its exact publication and diagnostic when
asking the operator to investigate.
The HTTP response also includes its envelope and JSON escaping, so its byte
size can exceed the durable manifest file's size, especially for Unicode paths.

The browser shares finite read concurrency and a 32 MiB budget for encoded
retained evidence. That budget is not a JavaScript heap or browser-process memory
ceiling. Large manifests and multiple private views can exhaust it. Leaving a
repository detail releases its owned evidence; a later visit revalidates the
selected publication. Browser memory also includes fonts, accessibility data,
rendering and runtime allocations.

When the tab becomes hidden, Jobs reads stop and late responses cannot establish
fresh evidence. Returning to the visible authenticated page can read the selected
job again using GETs. **Pause progress** affects this browser only; after a finite
observation limit, use **Resume progress** to read current state. A backend job
continues independently. Closing or reloading the browser does not cancel it;
find its public ID in server history after reconnecting. Exact measured byte
values stay exact, and an unknown total never becomes an invented percentage.
See [observation and recovery](operations.md#finite-observation).

In **Advanced history**, hidden pages also stop original-operation and protected
outcome reads. Original configuration/host confirmations remain deliberate
actions under their original keys. Preserve those legacy handles and unknown
external effects through interruption and interface reload; their absence does
not authorize replacement work or block unrelated modern jobs. Browser storage
may be required to retain legacy recovery metadata, without becoming a normal
Library or Jobs prerequisite.

Saving an imported legacy original handle gives local feedback without moving focus:
a rejected handle is an error alert, while a successful save uses a polite
status announcement. Neither result submits an operation or starts observation;
choose **Observe original operation** explicitly.

Automated accessibility checks cover specific interface states; they do not
establish full accessibility conformance for every browser, assistive technology
or archive. Keyboard and screen-reader workflows require their own checks with
the matching installed interface. If your reader cannot reach a table row, use
its explicit file-number/page controls and preserve the exact
publication when reporting the problem. Do not infer success from missing or
unannounced evidence.
