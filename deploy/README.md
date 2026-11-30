# deploy/

Compose files, deployment scripts and the offline bundle.

- Every GPU service declares an explicit memory cap from ADR 0002.
- Secrets come from gitignored local files only. Never commit them.
