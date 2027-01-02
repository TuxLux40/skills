---
name: support-ticket
description: Use when drafting or improving support tickets, customer support requests, complaints, billing or account inquiries, bug reports, escalations, and product feedback (DE/EN). Trigger terms include Support-Ticket, Kundenservice, Bug-Report, Eskalation, Helpdesk, Zendesk, Freshdesk, Intercom, Jira Service Management, Beschwerde, Reklamation, Produktrückmeldung, support ticket, customer support, bug report, escalation, complaint, product feedback.
---
# Support ticket writing

Write clear, factual support tickets that automated triage and human agents can classify and route correctly.

## 1. Classify the request

Use the information the user provides. Split several unrelated issues into separate tickets, because helpdesk systems usually assign one category and one queue per ticket. Ask only for details that are essential and missing, and use clearly marked placeholders for any optional detail that is not yet available.

Choose the ticket type:

- **General, billing, or account issue:** a billing error, contract question, cancellation, refund, or account access problem.
- **Bug report:** the product behaves differently from how it is supposed to behave.
- **Product feedback:** a suggestion, feature request, or opinion about the product.

Do not combine product feedback with a bug report.

If the request is pure product feedback, warn the user before drafting. Classic support queues usually apply a `product-feedback` tag, send a polite reply saying that the feedback was forwarded to the product team, and close the ticket. If the user wants a change to the product, recommend channels with more influence:

- The official product forum or feedback board, where other users can vote or add similar requests.
- A public report in a community or on social media, such as LinkedIn.

Draft a support ticket for product feedback only if the user still wants one. When suggesting a public post, remind the user to leave out private account details.

## 2. Understand typical helpdesk triage

Modern helpdesks such as Zendesk, Freshdesk, Intercom, and Jira Service Management often classify incoming tickets automatically, using rules or AI. The exact behavior depends on the provider's configuration. Classification commonly relies primarily on the subject line and the first paragraph to identify:

- The intent and topic, such as a bug, billing problem, cancellation, or feature request.
- Product and feature names.
- The language of the ticket.
- The sentiment and tone.
- The customer tier or account status.

Subsequent rules then either send a self-service deflection message, such as links to help center articles, or route the ticket to a specialist queue. Put the most important information at the beginning so both the classifier and the human reader see it.

## 3. Write the subject and opening

Write the subject line like a search query:

```text
[Product/Feature] + [concrete symptom / error code / contract or policy reference]
```

Use the official product and feature names. For example, write `Billing - Duplicate charge on invoice INV-0001` or `Mobile app - Export fails with error E-104`. Avoid generic subjects such as "Help", "Feedback", or "Urgent!".

Put the context in the first two sentences:

1. State the account status or subscription tier, if relevant, and describe the concrete problem.
2. State explicitly what outcome the user wants.

## 4. Preempt first-line deflection

Briefly list the documentation, standard fixes, or settings the user has already checked, and give the result of each. This reduces the chance that first-line support reflexively closes the ticket with a help center article or asks the user to repeat those checks.

Include only steps the user actually took. Do not invent troubleshooting steps, errors, dates, or customer history.

## 5. Escalate with facts

If the issue is unresolved after a previous contact, or if it has a significant impact, ask directly for review by the responsible specialist team. Mention previous ticket numbers and the user's relevant customer context:

- How long the user has been a customer.
- The subscription or plan tier.
- The concrete impact, such as lost time, blocked work, or an incorrect charge.
- Relevance to renewal or cancellation, if the user has actually expressed this.

State these facts calmly. Do not use an angry tone, exaggerations, or threats. Omit this context if it is irrelevant or unknown.

## 6. Write bug reports for engineering

Include everything a second-line agent or engineer needs to reproduce and investigate the bug:

- Reproducible step-by-step instructions.
- Expected behavior and actual behavior.
- Date and time of occurrence, including the timezone.
- The exact error text.
- The environment, including operating system, app or browser version, and device where relevant.
- A screenshot or a short log excerpt.

If the bug occurs only intermittently, say how often it occurs. Before attaching logs or screenshots, remove passwords, tokens, session data, and unrelated personal information.

Before drafting a GitHub bug report for an external repository, always inspect the repository's issue templates in `.github/ISSUE_TEMPLATE/` and their required fields, and search existing issues for duplicates. Fill in the appropriate template and all of its required fields.

When direct submission to GitHub is not possible, for example because of missing permissions on a third-party repository or because the approval card is unavailable on mobile, provide a ready-to-open, pre-filled link so the user can submit the report in one tap:

```text
https://github.com/<owner>/<repo>/issues/new?template=<template-file>&title=<encoded-title>&body=<encoded-body>
```

URL-encode every parameter value. For Markdown templates, use `title` and `body`. For YAML issue forms, use the file name in `template` and prefill each field through its `id` as a query parameter. If the repository has no issue template, omit the `template` parameter. Never include secrets or private personal information in the link.

If the resulting URL is too long for the browser or GitHub, shorten secondary details or provide the full report as separate text alongside the link.

## 7. Style

Write in direct, factual, neutral, plain prose, using complete sentences. Write the ticket in the language the user wants to use. Avoid submissive wording, overly formal phrases, filler pleasantries, insults, and sarcasm. Keep the ticket short enough to read in one pass.

Present the result as a draft. Do not send a ticket or publish a public post unless the user explicitly authorizes that specific submission.

## Templates

Fill in the placeholders, translate the labels into the ticket language, and delete optional lines that do not apply.

### General, billing, or account issue

```text
Subject: [Product/Feature] - [concrete symptom / error code / contract or policy reference]

I have [subscription tier or account status], and [concrete problem with the relevant invoice, order, or contract reference]. I would like you to [explicit desired outcome].

Details:
- [Date and time with timezone]: [what happened]
- Impact: [concrete effect on the user]
- Previous ticket: [ticket number, if any]

Already checked:
- [Documentation, standard fix, or setting]: [result]
- [Documentation, standard fix, or setting]: [result]

Customer context:
- [Customer tenure, plan tier, and truthful renewal relevance, if applicable]

Attachments:
- [Relevant invoice, screenshot, or confirmation]

[Name or account identifier, only as needed]
```

### Bug report

```text
Subject: [Product/Feature] - [concrete symptom] - [error code]

On [platform and version], [concrete unexpected behavior]. Please investigate and fix this issue[, and provide a workaround].

Steps to reproduce:
1. [Initial state]
2. [Action]
3. [Action]

Expected behavior: [what should happen]
Actual behavior: [what happens]
Frequency: [always / intermittent, with frequency]
Occurred: [YYYY-MM-DD HH:MM timezone]

Error message:
[Exact error text, if any]

Environment:
- App or product version: [version]
- Operating system: [name and version]
- Browser or device: [name and version, if relevant]

Impact: [who or what is affected]

Already checked:
- [Documentation, standard fix, or setting]: [result]

Attachments:
- [Screenshot]
- [Short redacted log excerpt]

Customer context:
- [Subscription tier, previous ticket, customer tenure, or truthful renewal relevance, only if relevant]
```

## Pre-send checklist

- [ ] The ticket covers exactly one issue and does not mix a bug with product feedback.
- [ ] The subject names the product or feature and the concrete symptom, error code, or reference.
- [ ] The first two sentences state the relevant account status, the problem, and the desired outcome.
- [ ] All facts, references, and timestamps are accurate, and timestamps include a timezone.
- [ ] Previously checked documentation and fixes are listed with their results.
- [ ] Any customer context is truthful and phrased calmly.
- [ ] Bug reports include reproduction steps, expected and actual behavior, error text, environment, and relevant attachments.
- [ ] Attachments and logs contain no passwords, tokens, or unrelated personal information.
- [ ] All placeholders are filled in or removed, and the wording is direct and neutral.
