# Security

## What Limber may be used for today

Limber is for demonstration and consented study use. It is **not approved for real clinic patients**.

- The hosted demo at <https://limber-demo.vercel.app> holds simulated patients only, and refuses to start on a
  record without the simulated-data marker.
- A local install keeps its record and files on that computer.
- Using Limber with real patients needs a compliance review first (see `.specify/memory/constitution.md`,
  Principle III). That review has not been done.

## Reporting a vulnerability

Please report it privately, not in a public issue.

1. Open the repository's **Security** tab on GitHub.
2. Choose **Report a vulnerability** and describe what you found: the page or file, the steps, and what an
   attacker gains.

The maintainer reads every report and normally replies within a week. Please give a fix time to ship before you
publish anything. If the report involves the hosted demo, say so: it can be taken down while it is fixed.

Testing against the hosted demo is welcome within these limits:

- Use only the demo accounts you were given, and only simulated data.
- No denial of service, no automated scanning that floods the site, and no attempts against other people's
  accounts or against the hosting providers themselves.

## In scope

- This repository's code: the patient app, the clinic app, the record, the AI assistant, and the deploy scripts.
- The hosted demo.

## Out of scope

- Findings that need a stolen device that is already signed in.
- Vulnerabilities in a dependency with no way to reach them through Limber. They are still worth a note.
- The Ultralytics, TensorFlow.js and Anthropic services themselves: report those to their maintainers.

## What is checked automatically

- **Secrets**: GitHub secret scanning and push protection are on for this repository.
- **Dependencies**: every CI run audits the installed packages and the hosted demo's requirements against known
  vulnerabilities (`pip-audit`), and a finding blocks the merge. GitHub's dependency alerts are on. Advisories
  that do not apply are listed with the reason in `.github/workflows/tests.yml`.
- **Tests**: every change reaches `main` through a pull request with the full test suite.
