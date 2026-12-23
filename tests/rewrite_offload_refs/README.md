# Tests for rewrite_offload_refs.py

    python3 run_tests.py              # all cases
    python3 run_tests.py -k NAME      # one case (repeatable)
    python3 run_tests.py --keep       # keep the rewritten sources and builds
    FC=/path/to/gfortran python3 run_tests.py

Needs Python 3.6 or later and gfortran (developed with 16.2).  For every `cases/NAME/` the harness
runs the tool, compiles and runs the original and the rewritten program (`-cpp -std=f2018
-fcheck=all -g`, plus `-fopenmp` if a source has `!$omp`) and requires identical output, checks
that a second run of the tool on its own output changes nothing, and checks `expect.json`.

`expect.json` keys, all optional: `options` (extra tool options), `fflags` (extra compiler flags),
`rewritten`, `two_versions` (numbers of constructs), `left_reasons`, `tests` (exact sets),
`whole` (the structures used whole, one name per use),
`strict_exit`, `aliases`, `not_aliases` (selectors), `must_contain`, `not_contain` (regular
expressions over the rewritten sources).  Source files are compiled in name order.

## Cases

| Cases | What they cover |
|---|---|
| `alloc_arrays`, `scalar_members`, `nested_struct` | basic members |
| `dc_header`, `dc_bounds_option`, `do_locality_macro`, `nested_dc` | `do concurrent` headers, locality, nesting |
| `omp_teams_loop`, `omp_block`, `omp_map_member` | OpenMP target loops and blocks |
| `pointer_leave`, `pointer_alias`, `pointer_alias_pure`, `pointer_default` | pointer array components |
| `absent_*`, `pointer_base_obc`, `optional_base`, `guard_leave` | members that may be absent |
| `unconditional_alloc`, `no_infer_present`, `alloc_inferred_from_inquiry`, `check_present_option` | presence inference |
| `oneline_loops`, `two_loops_one_line`, `continuation`, `split_name`, `percent_in_strings`, `decl_shares_line` | source layout |
| `name_collision`, `name_clash_between_paths`, `long_names`, `long_designator` | alias names |
| `left_as_written`, `member_in_subscript`, `multi_file`, `allocatable_dummy_arg`, `scalar_call_argument` | references that cannot simply be renamed |
| `named_construct*`, `cpp_*`, `function_and_internal`, `existing_associate_and_case` | other constructs |
| `static_memory_*` | `ALLOCABLE_` members in dynamic- and static-memory builds |
| `submodule_procedure` | `module procedure` bodies in a submodule |
| `scalar_assigned_elsewhere`, `marker_line_width` | a scalar assigned on the device; the 120-character limit |
| `constructs_option` | `--constructs=do-concurrent` leaves OpenMP target constructs alone |
| `structure_used_whole` | a structure passed whole to a procedure is reported |

`known_failures.txt` lists the cases that fail because of the tool.  They still print FAIL (marked
`(known)`) and make the exit status non-zero.

The `dc_header` case uses `reduce`, which gfortran accepts only with `-std=f2023` (set in its
`expect.json`).  Without a GPU the target regions run on the host, so stale device copies cannot
be detected here.
