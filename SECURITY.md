# Security

refmark sends only reference strings to public scholarly APIs. The body text of a document is read locally and never sent. Links are opened only with `--check-urls`, and requests to private or local addresses are refused, including after redirects.

If you find a way to make refmark send other document text, reach a private address, or write outside the output file, please report it privately through GitHub's "Report a vulnerability" button on the Security tab instead of opening a public issue.
