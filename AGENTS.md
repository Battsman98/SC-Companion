# Project instructions

- Before deploying or pushing any update that changes the Discord bot used by Peep or SC Companion, ask the user for confirmation. Continue asking before every Discord-bot deployment until the user explicitly revokes this instruction.
- Peep remains the private home-server, website OAuth, inventory identity, feedback, ticket-support, and administrative Discord application.
- SC Companion is the separate public-install Discord application. Do not replace Peep's Discord credentials or route website authentication/support through SC Companion unless the user explicitly changes this architecture.

## Production releases

- Build releases from a fresh fetch of the intended Render service's linked branch. The website and SC Companion worker deploy from `codex/sc-companion-public`. The Peep worker deploys from `main`.
- Check each intended service's linked branch and build filters before pushing. Review the outgoing commits for Discord bot changes and obtain the required confirmation before a push can trigger a bot update.
- Verify the intended commit in each affected service's Render deploy history after it becomes live. For the website, also check the revision returned by `/api/health`. A local commit, a GitHub push, or a Discord changelog entry alone does not establish that a release is live.
