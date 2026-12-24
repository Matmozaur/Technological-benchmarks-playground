# Change request: `--ignore-whitespace`

Add an option `--ignore-whitespace`: lines are compared after removing leading and trailing ASCII
whitespace (space, tab, `\r`); the printed line is the trimmed form. It combines with
`--ignore-case`. Lines that become empty after trimming are still counted (as the empty line).
Unknown combinations keep the existing error behaviour (exit 2).

Acceptance criteria:
1. `printf ' a\na \n\ta\n' | scripts/run.sh --ignore-whitespace` prints `3<TAB>a`.
2. Without the option, behaviour is unchanged (all delivered tests still pass).
3. The delivered automated tests cover the new option (at least: trimming, combination with
   `--ignore-case`, empty-after-trim lines).
