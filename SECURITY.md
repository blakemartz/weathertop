# Security

Please report a vulnerability privately, through the repository's "Report a vulnerability" (security
advisories) page, not in a public issue.

What to know when deploying:
- The API and the UI are unauthenticated and serve only public list prices. Put them behind your own access
  control if your usage estimates shouldn't be visible to everyone who can reach the host.
- The one secret is the database URL, which holds the password. It is read from the environment (a Secret in
  a cluster) and never logged.
- The service makes outgoing requests only to its configured sources.
