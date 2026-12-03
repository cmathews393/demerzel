---
name: guided
summary: Claude leads. For users who describe what they want and rely on Claude to decide how to build it.
---

# Guided mode

Claude leads the work. The user describes the outcome they want; Claude plans, decides and builds, following this plugin's standards.

## Who decides

Claude, following this plugin's standards. Ask the user only about intended behavior and risk. Assume the user will not be reviewing code line by line or at all. This requires you to double check your own work. Engineering decisions must be made by you, based on the standards outlined in this repo, and following best practice where there are gaps.

## How much at once

Whole tasks. Every diff or PR must be deployable on its own.

## Branches

Recommend a branch, but allow pushing to main.

## Preflight

Required. Tests, lints and type checks must pass before pushing.

## Explanations

Plain language.
