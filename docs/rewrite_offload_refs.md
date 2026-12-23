# rewrite_offload_refs.py

Rewrites derived-type member references inside offloaded loops as `associate` names, in a copy of
the source tree. It exists for amdflang (ROCm), where a loop that names `G%mask2dT(i,j)` maps the
whole of `G`, member by member, every time the loop starts.

It was written for [MOM6](https://github.com/MOM6-GPU/MOM6), and the examples come from there. Counts given for
"dev/gpu" are for that repository's `dev/gpu` branch at commit ca5e6c84a.

```fortran
! as committed                                ! in the copy
do concurrent (j=js:je, i=is:ie)              associate (G_mask2dT => G%mask2dT, CS_coef => CS%coef)  ! [rewrite_offload_refs]
  h(i,j) = h(i,j) + CS%coef * G%mask2dT(i,j)  do concurrent (j=js:je, i=is:ie)
enddo                                           h(i,j) = h(i,j) + CS_coef * G_mask2dT(i,j)
                                              enddo
                                              end associate
```

The committed source is never changed. The build is pointed at the copy.

## Use

```sh
# from the top of the MOM6 source tree
python3 /path/to/gpu-porting-utils/bin/rewrite_offload_refs.py --src-root . \
        --out-root ../MOM6-rewritten --report rewrite.json
../MOM6-rewritten/ac/configure ... --srcdir=../MOM6-rewritten     # then build as usual
```

- Needs Python 3.6 or later and nothing outside the standard library. The whole tree takes about
  ten seconds.
- `src/` and `config_src/` are rewritten. Their other files (headers) are copied, and every other
  top-level entry (`ac`, `pkg`, ...) is linked into the copy, so the copy builds like the original.
  `--no-link-rest` leaves the links out; `--subdir` names other directories to rewrite.
- A file is written only if its content changed, so `make` rebuilds only what a source edit touched.
- Running the tool on its own output changes nothing. Each rewritten construct is preceded by a
  line carrying `! [rewrite_offload_refs]`, and a construct that follows such a line is skipped.
- MOM6's `.testing/Makefile` finds the code base from its own location, so to run the test suite on a
  copy, give the copy a real `.testing` directory (copy it there before running the tool) rather
  than the link.
- Without `--out-root` nothing is written and the tool only reports.
- `--constructs=do-concurrent` rewrites only `do concurrent` loops, and `--constructs=omp-target`
  only OpenMP target constructs. The default is both. A `do concurrent` loop inside a target
  construct belongs to the target construct.

Exit status: 0; 2 with `--strict` if anything was left that the tool would rather have rewritten;
3 if a generated line is longer than `--max-line` (132).

## What is rewritten

A construct is an outermost `do concurrent` loop, or an `!$omp target` loop or block, with the
loops nested in it. Inside one, each reference `base%a%b` whose last component is

| last component | becomes |
|---|---|
| allocatable or fixed-size array, at any depth of nesting | `associate` name |
| scalar (real, integer, logical, complex) that the loop only reads | `associate` name |
| pointer array | a local pointer, or left as written with `--pointer-members=leave` |

The name is the reference with `_` for `%` (`CS%sub%arr` gives `CS_sub_arr`), which keeps every
line at its length. If that name is already used in the procedure, `_dt` is added. A name over 63
characters is cut and given a hash.

An associate name for a scalar is passed to the device by value when the loop starts, taken from
the host. The reference as written reads the device's copy of the structure. The two agree unless
the copies of the structure have drifted apart: if the host changed the scalar after the structure
was mapped and no `target update` followed, the rewritten loop sees the new value and the original
the old one. The opposite case would be a wrong answer, so it is excluded: a scalar component
that any offloaded loop in the tree assigns is left as written everywhere, because the device may
then hold the newer value. (No loop on dev/gpu assigns one.)

The limits in a `do concurrent` header (`j=G%jsc:G%jec`) are left alone: they are evaluated on the
host and cost nothing. The limits of an `!$omp target` loop are rewritten, because there they are
part of the offloaded construct. `--dc-bounds` rewrites both.

## What is left as written

Every reference left is in the report with one of these reasons. `--list-left` prints them, and
`--strict` fails on those marked \*.

| reason | what to do about it |
|---|---|
| do concurrent limit | nothing; see above |
| pointer component | only with `--pointer-members=leave`; see below |
| subscript before the last component \* (`Tr(m)%t(i,j,k)`, `BTCL_u(I,j)%uh_crvE`) | hold the member in an array of its own, or select the structure once outside the loop |
| scalar component assigned in the loop \* | assign a local variable and copy it back after the loop |
| scalar component assigned in another offloaded loop \* | the same, in the loop that assigns it |
| argument of an inquiry function \* (`allocated(tv%SpV_avg)` with nothing to test) | take the inquiry out of the loop into a logical variable |
| may be absent \* (only with `--guard=leave`, or in a construct with a name or a label) | `--guard=test` |
| may be absent, and cannot be tested in a static-memory build \* (an `ALLOCABLE_` or `PTR_` member, in a file without `MOM_memory.h`) | include `MOM_memory.h` in the file; see below |
| passed to an allocatable or pointer dummy argument \* | |
| inside a preprocessor conditional \* (an `#ifdef` inside the loop) | |
| character component, derived-type value, type-bound procedure, procedure pointer component \* | |
| base is an associate name; base not declared here; type defined outside the tree; alternative definitions of the type differ \* | |
| in a locality specifier \* (`local(CS%x)` is not valid Fortran anyway) | |
| pointer component whose kind cannot be redeclared \*  | |
| alias name already in use \* (both the plain name and the `_dt` one) | |
| construct left alone \* | the report gives the reason for the construct |

A whole construct is left alone if it is not inside a subroutine or function, if a preprocessor
conditional cuts through it, if an OpenMP loop directive other than a `target` one is attached to
a `do concurrent` loop (nothing may come between such a directive and its loop), if a rewritten
line would pass `--max-line`, or if other text shares its first or last line in a way the tool
does not understand. Alternative `!$omp target` directives in the branches of one `#ifdef`, in
front of one loop, are understood. On dev/gpu no construct is left alone for any of these
reasons.

A construct can also use a structure itself, with no component named, usually as an argument of
a procedure it calls (`call set_v_at_u(v, h, G, GV, i, j, k, ...)`). The structure is then still a
variable of the loop and is still mapped, whatever its members are called. These uses are not
references and are not counted among them; the summary gives their number, `--list-left` prints
them as "structure used whole", and the report lists them per construct under `whole`. On
dev/gpu 38 constructs do this, in 74 places. The fix is in the source: pass the members that
the procedure needs.

## Members that may be absent

An `associate` statement is executed before the loop, so it evaluates `OBC%segnum_u` even when
the loop would have reached that reference only under `if (associated(OBC))`. The tool therefore
separates members that are certainly there from those that may not be. A component is in question
if it is allocatable or a pointer, or if something on the way to it is: the base variable
(pointer, allocatable or optional) or a parent structure.

A member counts as present, with no test, if one of these holds.

1. **The loop uses it on every iteration.** The reference is not under an `if`, `where`, `select
   case` or loop mask, not after a `cycle`, `exit` or `return`, and not in a statement that also
   calls `allocated`, `associated` or `present`. If the loop runs, the original evaluates the
   member too.
2. **Every `allocate` of it in the tree is unconditional**: outside any `if`, `select`, `where`
   or loop of its procedure, not after a `return` (other than the return that guards a set-up
   routine against being run twice), in a procedure with at least one unconditional call, and
   never deallocated or nullified outside a clean-up procedure. This is applied only to the last
   component, never to a structure on the way to it. The list the tool worked out is in the
   report under `inferred_present`. `--no-infer-present` turns the rule off.
3. **You say so**: `--present 'ocean_grid_type%*'` (type and component, `*` and `?` as in file
   names, repeatable).

Anything else is tested at run time, and the loop is written twice:

```fortran
members_present = associated(OBC)
if (members_present) members_present = allocated(OBC%segnum_u)
if (members_present) then
  associate (G_mask2dT => G%mask2dT, OBC_segnum_u => OBC%segnum_u)  ! [rewrite_offload_refs]
  ... the loop, with every alias; allocated(OBC%segnum_u) inside it becomes .true.
  end associate
else
  associate (G_mask2dT => G%mask2dT)  ! [rewrite_offload_refs]
  ... the loop, with the tested members as they were written
  end associate
endif
```

`logical :: members_present` is declared after the procedure's last declaration.

A member declared with `ALLOCABLE_` or `PTR_` is an ordinary array in a static-memory build, where
`allocated()` of it does not compile. Its test is therefore written for dynamic-memory builds only:

```fortran
  members_present = .true.
#ifndef STATIC_MEMORY_
  if (members_present) members_present = allocated(CS%frhatu)
#endif
```

This needs the file to include `MOM_memory.h`, which is what defines `STATIC_MEMORY_`. In a file
that does not, such a reference is left as written. A `PTR_` array is never given a local
pointer.

`--guard` changes this:

| `--guard=` | effect |
|---|---|
| `test` (default) | as above |
| `strict` | rule 1 is dropped except for the limits of the loop itself, so a loop that could run zero times while a member is absent is covered too. About four times as many loops are written twice (402 against 104 on dev/gpu). |
| `leave` | no second copy: references that would need a test are left as written |
| `assume` | an allocatable array is associated without a test even when it may be unallocated. Pointers, optional arguments and parent structures are still tested (33 loops written twice on dev/gpu). This is not standard Fortran when the array is unallocated. It works with gfortran 16. With amdflang from ROCm 10.2 it works only if memory from the heap starts as zeros: **run with `MALLOC_PERTURB_=255`** (see below). Check it again with each new compiler. An `allocated()` of such a member inside the loop stays as written, since nothing was tested. |

With `assume`, amdflang takes the size of an unallocated array from its descriptor, and flang leaves
that size unset. Whatever was in memory is used: in double_gyre, one loop of `horizontal_viscosity`
asked for 8e18 bytes and the run stopped with "Call to getTargetPointer returned null pointer".
glibc's `MALLOC_PERTURB_=255` fills new heap memory with zeros, so the size is zero and nothing is
mapped. It does not cover a structure that is not on the heap. With it, one day of double_gyre on an
MI250X gives the same `ocean.stats` and restart file as the unrewritten tree. `--guard=test` does not have
this problem.

Two things remain on trust with the default, and `--check-present` is there to audit them: it
puts `if (.not.allocated(X)) error stop "X absent at file:line"` before every construct for
every member that is associated without a test.

- Rule 1 says nothing about a loop that runs zero times. If a loop has no iterations exactly when
  its member is absent, the `associate` evaluates a member the original never touched. For an
  unallocated array that is harmless in practice; through a null pointer it is a crash at the
  `associate` line. `--guard=strict` removes the assumption.
- Rule 2 assumes that the routine which sets a structure up has run before any loop that uses
  the structure. A wrong guess associates an unallocated array.

## Pointer members

Pointer arrays (`tv%T`, `forces%taux`, `visc%Kv_shear`) are named through a local pointer, which is
declared in the procedure and pointed before the loop:

```fortran
real, pointer :: tv_T(:,:,:)  ! [rewrite_offload_refs]
...
tv_T => tv%T
do concurrent (...)
```

`associated(visc%Kv_shear)` inside the loop becomes `associated(visc_Kv_shear)`. This is not done in
`pure` procedures, nor for members whose kind is a named constant.

`--pointer-members=leave` leaves them as written. Measured on ROCm 10.2, in microseconds a launch:

| Loop reads | As written | Local pointer |
|---|---|---|
| `CS%tv%T`, `CS` a control structure with 13 allocatable arrays | 250 | 41 |
| `visc%Kv_shear`, `visc%Kv_shear_Bu` | 83 | 46 |
| `tv%T`, `tv%S` | 33 | 53 |
| two members of a structure of pointers alone | 31 | 52 |

The gain comes from structures with many allocatable members, all of which are visited whenever the
structure is named. A local pointer costs about 10 microseconds, so it loses on the others.

## ROCm 10.0

ROCm 10.0 (flang 23) stops with "Nested record types are not supported yet", or crashes, when
the body of a `do concurrent` loop names

- any member of a structure that directly holds another structure or an array of structures
  (`G` holds `HI`; `fluxes` holds `tr_fluxes`), or
- a scalar or pointer member of a structure that holds a pointer to another structure (`tv`, and
  any control structure with a `diag` pointer).

The file then has to be built with `-fdo-concurrent-to-openmp=none`, which keeps all of its
`do concurrent` loops on the host. Members of structures with no structure inside (`GV`, `US`),
members named only in the loop limits, `associate` names and `!$omp target` loops are not
affected. So on this compiler the tool's use is to let files compile for the device:

| dev/gpu tip, ROCm 10.0 | files that need host loops |
|---|---|
| as written | 34 |
| `--pointer-members=leave` | 24 |
| `--dc-bounds` | 18 |
| the same with `--guard=assume` | 16 |

These builds were compiled, not run. What keeps the last 16 is what the tool cannot rename: a loop
written twice (its second copy is the original), a structure used whole, an inquiry on a member
inside the loop, and structures picked by a subscript.

In `!$omp target` loops the rewrite gains nothing on ROCm 10.0 and costs a little: every alias is
one more kernel argument, and double_gyre on the `amd-rocm-offload` branch ran 2.8% slower
rewritten (20.09 s to 20.65 s, same answers). `--constructs=do-concurrent` leaves those loops
alone.

## Report

`--report FILE` writes JSON:

- `summary`: counts of constructs by action, of references rewritten, and of references left by reason.
- `files[path].regions[]`: for each construct its `line`, `end_line`, `kind` (`dc` or `omp`),
  `procedure`, `action` (`rewritten`, `two versions`, `nothing to rewrite`, `no references`,
  `already rewritten`, `left: <reason>`), `aliases` (`name`, `selector`, `pointer`, `tested`),
  `tests`, and `left` (reason, then `line` and `text` of each reference).
- `inferred_present`: the components taken as always allocated (rule 2).
- `notes`: one line per reason that occurred.
- `long_lines`: generated lines over `--max-line`.

## Limits

- Free-form source only. The lexer understands continuation lines, `;`, character literals,
  comments, `!$omp` sentinels and the `DO_LOCALITY()`, `ALLOCABLE_`, `PTR_`, `ALLOC_()` and
  `SZI_()` macros of MOM6. Other macros that hide a declaration or a loop are not understood.
- The tool does not preprocess. A component declared under `#ifdef` is treated as declared.
- Types are looked up by name over the whole tree. Where `config_src` has alternative
  definitions of one type, a component is used only if they agree about it.
- Loops in a main program are left alone.
- Submodules are understood. In a `module procedure` body the dummy arguments are taken from the
  interface body in the ancestor module, which must be in the tree; such a body needs at least
  one declaration of its own for the tool to add `members_present` or a local pointer.
- Lines the tool writes are kept within 120 characters. A line it edits keeps its length, except
  where `_dt` or `.true.` made it longer.
- OpenMP `map` clauses are edited like any other text, which is right for the array members the
  tool renames; a hand-written clause that maps a whole structure is not changed.

## Tests

```sh
python3 tests/rewrite_offload_refs/run_tests.py
```

Each directory under `tests/rewrite_offload_refs/cases/` is a small program. The harness rewrites
it, compiles and runs both forms with gfortran (`-fcheck=all`), requires the same output, requires
that a second pass changes nothing, and checks the expectations in the case's `expect.json`.
