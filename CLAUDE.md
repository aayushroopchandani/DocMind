# CLAUDE.md

## Testing with real APIs

The project owner gave permission on 23 December 2026 to test with the real APIs,
such as the Gemini models. You don't need to ask before a test call.

- **Gemini, through OpenRouter:** the main model is `main_llm_model` in
  `backend/config/settings.py`. OpenRouter retires models, and calls to a retired
  one fail with a 404. To check every model for free, run this from `backend/`:
  `CHECK_LIVE_MODELS=1 .venv/bin/python -m unittest tests.test_llm_models`
- **Embeddings, from OpenAI:** `text-embedding-3-small`.
- **Keys:** they are in `backend/.env`, which the backend loads by itself. Never
  print them, commit them or copy them into another file.
- **Cost:** these calls cost money, so there is a limit: at most 10 real questions
  per problem (about 20 calls, $0.06). Ask before going over it.
  - Use the normal tests with a scripted AI while building. They are free.
  - Ask the real model once, at the end. After a fix, ask only the questions that
    failed again. These count toward the 10.
  - The 16 standard questions go over the limit, so ask first. Run them once per
    finished step, not per problem.
  - Say how many calls you made and what they cost.
- **Real data:** test with made-up data and a throwaway database. Ask first
  before changing or deleting anything in the real MongoDB or Cloudinary,
  including running a migration there.
