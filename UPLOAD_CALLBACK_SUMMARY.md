# Upload hooks: summary

Full plan: [UPLOAD_CALLBACKS.md](UPLOAD_CALLBACKS.md).

## Goal

Let each deployment add its own checks, such as virus or PII scanning,
which every uploaded file must pass before anyone can use it. A file
that fails is rejected and never stored.

## The problem today

Uploads are written straight into the folder they are served from,
under a hidden name, and then renamed. The hidden name keeps them out
of the web app, but agent sandboxes and other processes on the server
can read them mid-upload. A crash can also leave partial files behind
for good. Scanning in that position would expose unscanned files while
the scan runs.

## The change

1. Each upload is first written to a private staging area, outside
   every served folder.
2. The configured checks run on the staged file.
3. If every check passes, the file moves into place in one step. If any
   check fails, it is deleted and the user gets an error.

So a file reaches the folder users and agents can see only after it
has passed every check. If a scanner fails or times out, the upload is
refused by default.

## Decisions

- Checks are set once for the whole deployment, not per room.
- Checks accept or reject files; they cannot change them (redaction is
  deferred).
- Every upload to a room or a chat thread is audit-logged, whether it
  was accepted or rejected. Thread uploads are not logged today.
- A rejected upload gets a standard "content not acceptable" error
  (HTTP 422).
- The checks on one upload have a configurable overall time limit
  (default 5 minutes). If they run past it, the upload is refused with
  a "try again later" error.

## Phases

1. **Upload checks:** staging, the checks and their time limit, audit
   logging, cleanup of leftover files, docs, and an example check.
2. **Delayed release for slow scans:** accept the upload, keep it in
   staging while the checks finish in the background, then release or
   reject it. **This is waiting on decisions about how users are told
   the result:** how the uploader finds out, whether other room members
   are told, what the agent sees meanwhile, and what the separate
   frontend app has to show.

There are no checks at download time. Files that reach the upload
folders some other way (copied in by an operator, or uploaded before
the checks were turned on) are not scanned by soliplex, and
re-scanning stored files after a signature update is left to
operators.
