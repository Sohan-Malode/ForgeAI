# Phase 6G.3.2: Debug intent routing fix

The debug intent classifier now recognizes diagnose/investigate/root-cause language and evaluates it before generic project-modification patterns. This prevents negative constraints such as "Do not modify, create, replace, or delete any files" from being mistaken for a request to modify a project.

Regression coverage includes the exact Phase 6G.4 diagnostic prompt and a second named-file investigation prompt. No workspace execution, approval, or file mutation behavior changed.
