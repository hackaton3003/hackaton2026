---
name: pr-description
description: Write a clear pull request title and description from the current branch's changes. Use when the user asks to write, draft or improve a PR description, or to summarize a branch for review.
---

# PR description

## Steps
1. Find the base branch (usually `main`) and run `git log --oneline <base>..HEAD` and `git diff <base>...HEAD --stat`.
2. Read the diff for the files that matter most; skip lockfiles and generated code.
3. Write the description using the format below. Describe what changed and why; don't narrate each commit.

## Format
```
<Title: imperative, under 70 characters>

## What
- One bullet per meaningful change.

## Why
The problem this solves or the goal it serves.

## How to test
Steps a reviewer can follow to check it works.
```
