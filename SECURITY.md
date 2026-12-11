# Security policy

## Reporting

Please avoid publishing vulnerabilities, credentials, real declarations or supplier evidence in public issues. Contact the repository owner privately (GitHub private vulnerability reporting if enabled). Include a minimal synthetic reproduction and affected version or commit.

## Safe operation

- Keep workspaces, output archives and real supplier inputs outside Git. The default workspace is ignored.
- Use trusted rulepack provenance and independently verify its digest. Hashing alone is not authentication.
- Restrict local filesystem access; SQLite is not encrypted by default.
- Do not enable optional LLM fallback for sensitive material without approval and an appropriate data-processing arrangement. Supply `GEMINI_API_KEY` via the environment, never source code.
- Review dependency changes and validate all imports and outputs before production use. This project has not received an independent security or regulatory audit.
