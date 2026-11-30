# services/

Backend services and model-serving wrappers (Python 3.12).

- Services make no outbound network calls at runtime and use no hosted AI APIs (CLAUDE.md rule 5).
- Every GPU-backed service runs with an explicit memory cap from ADR 0002.
