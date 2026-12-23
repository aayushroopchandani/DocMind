# CLAUDE.md

## Testing with real APIs

The project owner gave permission on 23 December 2026 to test with the real APIs,
such as the Gemini models. You don't need to ask before a test call.

- **Gemini, through OpenRouter:** use `google/gemini-3.5-flash-lite`. OpenRouter
  has retired `google/gemini-2.5-flash`, so any code that still names it fails.
  See P1 in [docs/known-problems.md](docs/known-problems.md).
- **Embeddings, from OpenAI:** `text-embedding-3-small`.
- **Keys:** they are in `backend/.env`, which the backend loads by itself. Never
  print them, commit them or copy them into another file.
- **Cost:** these calls cost money. Keep test runs small, and say how many calls
  you made.
- **Real data:** test with made-up data and a throwaway database. Ask first
  before changing or deleting anything in the real MongoDB or Cloudinary,
  including running a migration there.
