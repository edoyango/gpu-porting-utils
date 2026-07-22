"""End-to-end CLI behaviour: input resolution, filters, diff mode."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import naccrank, parse_table, run_cli, sections, SAMPLE_LOG, SCRIPT

LOG = str(SAMPLE_LOG)


class TestInputResolution(unittest.TestCase):
    def test_file_argument(self):
        out, _, code = run_cli([LOG])
        self.assertEqual(code, 0)
        self.assertIn("LAUNCHES", out)
        self.assertIn("TRANSFERS", out)

    def test_stdin_when_no_files(self):
        out, _, code = run_cli(["--no-summary"], stdin=SAMPLE_LOG.read_text())
        self.assertEqual(code, 0)
        self.assertIn("TRANSFERS", out)

    def test_summary_present_by_default_and_suppressible(self):
        self.assertIn("SUMMARY", run_cli([LOG])[0])
        self.assertNotIn("SUMMARY", run_cli([LOG, "--no-summary"])[0])

    def test_empty_input_does_not_crash(self):
        out, _, code = run_cli([], stdin="")
        self.assertEqual(code, 0)
        self.assertIn("distinct rows: 0", out)

    def test_runs_as_an_executable_script(self):
        proc = subprocess.run([sys.executable, str(SCRIPT), LOG, "-n", "2"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("TRANSFERS", proc.stdout)


class TestFilters(unittest.TestCase):
    def rows(self, argv, section="TRANSFERS"):
        out, _, _ = run_cli([LOG, "--no-summary"] + argv)
        blocks = sections(out)
        if section not in blocks:
            return []
        return parse_table(blocks[section])[1]

    def test_type_transfers_keeps_both_directions(self):
        # Uploads and downloads are one section, so --type selects them as one.
        self.assertEqual({r["dir"] for r in self.rows(["--type", "transfers"])},
                         {"to", "from"})

    def test_type_transfers_leaves_no_launch_section(self):
        out, _, _ = run_cli([LOG, "--no-summary", "--type", "transfers"])
        self.assertNotIn("LAUNCHES", out)

    def test_type_launch_leaves_no_transfer_section(self):
        out, _, _ = run_cli([LOG, "--no-summary", "--type", "launch"])
        self.assertNotIn("TRANSFERS", out)

    def test_raw_verbs_are_no_longer_accepted(self):
        for verb in ("upload", "download"):
            with self.subTest(verb=verb), self.assertRaises(SystemExit):
                run_cli([LOG, "--type", verb])

    def test_type_choices(self):
        self.assertEqual(set(naccrank.TYPE_KINDS), {"launch", "transfers"})

    def test_func_regex(self):
        rows = self.rows(["--func", "zonal_mass_flux"])
        self.assertEqual({r["function"] for r in rows}, {"zonal_mass_flux"})

    def test_file_regex(self):
        rows = self.rows(["--file", "MOM_coms"])
        self.assertTrue(all("MOM_coms" in r["file"] for r in rows))

    def test_variable_regex(self):
        rows = self.rows(["--variable", "block_sum"])
        self.assertTrue(all("block_sum" in r["variables"] for r in rows))
        self.assertEqual({r["line"] for r in rows}, {"740", "742"})

    def test_variable_filters_records_not_rows(self):
        # Line 742 moves block_max_pos and block_sum(:); filtering on the
        # latter must leave only its record behind, not the whole group.
        rows = self.rows(["--variable", "block_sum"])
        row = next(r for r in rows if r["line"] == "742")
        self.assertEqual(row["variables"], "block_sum(:)")
        self.assertEqual(row["#var"], "1")

    def test_variable_is_a_regex_not_a_substring(self):
        self.assertEqual({r["line"] for r in self.rows(["--variable", "^h\\("])},
                         {"700"})

    def test_variable_drops_launches(self):
        # Launch lines carry no variable=, so any --variable empties the section.
        out, _, _ = run_cli([LOG, "--no-summary", "--variable", "block_sum"])
        self.assertNotIn("LAUNCHES", out)

    def test_variable_and_file_stay_separate_filters(self):
        # Both must match; they are ANDed, not ORed into one pattern.
        self.assertEqual(
            self.rows(["--variable", "block_sum", "--file", "MOM_continuity"]), [])
        self.assertEqual(
            {r["line"] for r in self.rows(["--variable", "block_sum",
                                           "--file", "MOM_coms"])},
            {"740", "742"})


class TestExcludeFilters(unittest.TestCase):
    """--exclude-* drops records the matching --* flag would have kept."""

    def rows(self, argv, section="TRANSFERS"):
        out, _, _ = run_cli([LOG, "--no-summary"] + argv)
        blocks = sections(out)
        return parse_table(blocks[section])[1] if section in blocks else []

    def test_exclude_file(self):
        self.assertTrue(all("MOM_coms" not in r["file"]
                            for r in self.rows(["--exclude-file", "MOM_coms"])))

    def test_exclude_func(self):
        # '?' is the location-less descriptor, which an exclude keeps.
        rows = self.rows(["--exclude-func", "increment"])
        self.assertEqual({r["function"] for r in rows}, {"zonal_mass_flux", "?"})

    def test_exclude_variable(self):
        rows = self.rows(["--exclude-variable", "block_sum"])
        self.assertTrue(all("block_sum" not in r["variables"] for r in rows))
        # 742 survives on its other variable, block_max_pos; 700 moves h(:,:,:);
        # '?' has no variable= at all.
        self.assertEqual({r["line"] for r in rows}, {"?", "700", "742"})

    def test_exclude_is_the_complement_of_the_include(self):
        every = {(r["file"], r["line"], r["dir"]) for r in self.rows([])}
        kept = {(r["file"], r["line"], r["dir"])
                for r in self.rows(["--func", "increment"])}
        dropped = {(r["file"], r["line"], r["dir"])
                   for r in self.rows(["--exclude-func", "increment"])}
        self.assertEqual(kept | dropped, every)
        self.assertEqual(kept & dropped, set())

    def test_exclude_keeps_records_missing_the_field(self):
        # The location-less module descriptor is not the file you named, so it
        # is also not the file you asked to hide.
        rows = self.rows(["--exclude-file", "MOM_coms"])
        self.assertIn("?", {r["file"] for r in rows})

    def test_exclude_variable_keeps_launches(self):
        # Launches carry no variable=, so no exclude can drop them.
        out, _, _ = run_cli([LOG, "--no-summary", "--exclude-variable", "block_sum"])
        self.assertIn("LAUNCHES", out)

    def test_include_and_exclude_on_one_field_are_anded(self):
        # The motivating case: drop block_sum, keep what is left matching 'l'.
        rows = self.rows(["-t", "transfers",
                          "--exclude-variable", "block_sum", "--variable", "l"])
        self.assertEqual({r["variables"] for r in rows}, {"block_max_pos"})

    def test_exclude_beats_include_on_an_overlap(self):
        # block_sum matches the include too; the exclude still wins.
        self.assertEqual(
            self.rows(["--variable", "block", "--exclude-variable", "block"]), [])

    def test_bang_is_now_an_ordinary_regex_literal(self):
        # The old leading-'!' negation is gone: it matches a literal '!' again.
        match = naccrank.build_filter(["!x"], None)
        self.assertTrue(match("a!x"))
        self.assertFalse(match("ax"))

    def test_unset_filters_build_nothing(self):
        self.assertIsNone(naccrank.build_filter(None, None))
        self.assertIsNone(naccrank.build_filter([], []))

    def test_build_filter_semantics(self):
        match = naccrank.build_filter(["l"], ["attach"])
        self.assertTrue(match("block"))
        self.assertFalse(match("attach_l"))  # hits the exclude
        self.assertFalse(match("box"))       # misses the include
        self.assertFalse(match(None))        # missing field fails an include
        self.assertTrue(naccrank.build_filter(None, ["attach"])(None))


class TestStackedFilters(unittest.TestCase):
    """Repeating a regex flag ANDs the patterns, it does not overwrite."""

    def rows(self, argv, section="TRANSFERS"):
        out, _, _ = run_cli([LOG, "--no-summary"] + argv)
        blocks = sections(out)
        return parse_table(blocks[section])[1] if section in blocks else []

    def test_a_later_pattern_does_not_replace_an_earlier_one(self):
        # With action='store' the second -V would win and block_max_pos would
        # come back; this is the regression that motivated the change.
        rows = self.rows(["-t", "transfers", "-V", "block_sum", "-V", "sum"])
        self.assertTrue(all("block_max_pos" not in r["variables"] for r in rows))

    def test_order_does_not_matter(self):
        a, _, _ = run_cli([LOG, "-q", "-Y", "block_sum", "-V", "l"])
        b, _, _ = run_cli([LOG, "-q", "-V", "l", "-Y", "block_sum"])
        self.assertEqual(a, b)

    def test_two_includes_must_both_match(self):
        self.assertEqual(self.rows(["-f", "MOM_coms", "-f", "PPM"]), [])
        self.assertTrue(self.rows(["-f", "MOM", "-f", "coms"]))

    def test_two_excludes_must_both_miss(self):
        rows = self.rows(["-X", "increment", "-X", "zonal"])
        self.assertEqual({r["function"] for r in rows}, {"?"})

    def test_stacking_works_on_every_field(self):
        for keep, drop in (("-f", "-x"), ("-F", "-X"), ("-V", "-Y")):
            with self.subTest(field=keep):
                # A pattern matching everything, ANDed with the same pattern as
                # an exclude, can never keep a row whatever field it reads.
                self.assertEqual(
                    self.rows(["-t", "transfers", keep, ".", drop, "."]), [])

    def test_single_use_is_unchanged_by_appending(self):
        one, _, _ = run_cli([LOG, "-q", "-f", "MOM_coms"])
        self.assertIn("MOM_coms", one)
        self.assertNotIn("MOM_continuity", one)

    def test_build_filter_ands_repeated_includes(self):
        match = naccrank.build_filter(["a", "b"], None)
        self.assertTrue(match("ab"))
        self.assertFalse(match("a"))

    def test_build_filter_ands_repeated_excludes(self):
        match = naccrank.build_filter(None, ["a", "b"])
        self.assertTrue(match("c"))
        self.assertFalse(match("a"))
        self.assertFalse(match("b"))

    def test_line_exact_and_range(self):
        self.assertEqual([r["line"] for r in self.rows(["--line", "742"])], ["742"])
        lines = {r["line"] for r in self.rows(["--line", "700-742"])}
        self.assertEqual(lines, {"700", "740", "742"})

    def test_min_hits(self):
        rows = self.rows(["--min-hits", "3"])
        self.assertTrue(all(int(r["hits"]) >= 3 for r in rows))

    def test_max_vars_truncates_the_variables_column(self):
        rows = self.rows(["--max-vars", "1", "--line", "742"])
        self.assertEqual(rows[0]["variables"], "block_max_pos, +1")

    def test_max_vars_zero_lists_all(self):
        rows = self.rows(["--max-vars", "0", "--line", "742"])
        self.assertEqual(rows[0]["variables"], "block_max_pos, block_sum(:)")

    def test_limit_keeps_the_hottest_rows(self):
        rows = self.rows(["-n", "1"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["hits"], "4")


class TestInsightFilters(unittest.TestCase):
    """-n must be applied *after* the insight filters, not before."""

    def test_only_ping_pong_keeps_only_flagged_rows(self):
        out, _, _ = run_cli([LOG, "--no-summary", "--only-ping-pong"])
        _, rows = parse_table(sections(out)["TRANSFERS"])
        self.assertEqual({r["line"] for r in rows}, {"740", "742"})
        self.assertNotIn("LAUNCHES", out)

    def test_limit_does_not_hide_qualifying_ping_pong_rows(self):
        # The hottest transfer overall (line 700, 4 hits) is not ping-pong; a
        # limit applied first would trim to it and leave an empty table.
        out, _, _ = run_cli([LOG, "--no-summary", "--only-ping-pong", "-n", "1"])
        _, rows = parse_table(sections(out)["TRANSFERS"])
        self.assertEqual([r["line"] for r in rows], ["740"])

    def test_only_small_block_keeps_only_flagged_rows(self):
        out, _, _ = run_cli([LOG, "--no-summary", "--only-small-block"])
        _, rows = parse_table(sections(out)["LAUNCHES"])
        self.assertEqual([r["block"] for r in rows], ["1"])
        self.assertNotIn("TRANSFERS", out)

    def test_limit_does_not_hide_qualifying_small_block_rows(self):
        # Hottest launch (line 707, block 128, 3 hits) has a fine block.
        out, _, _ = run_cli([LOG, "--no-summary", "--only-small-block", "-n", "1"])
        _, rows = parse_table(sections(out)["LAUNCHES"])
        self.assertEqual([r["block"] for r in rows], ["1"])

    def test_a_large_grid_is_never_flagged_on_its_own(self):
        # The grid=512 block=1 row is flagged for its block; grid=4 block=128
        # is not flagged at all. No threshold applies to the grid column.
        out, _, _ = run_cli([LOG, "--no-summary"])
        _, rows = parse_table(sections(out)["LAUNCHES"])
        by_grid = {r["grid"]: r[""] for r in rows}
        self.assertEqual(by_grid["512"], "!")
        self.assertEqual(by_grid["4"], "")
        self.assertEqual(by_grid["57"], "")

    def test_thresholds_are_configurable(self):
        # Nothing has a block below 1, so a threshold of 1 flags nothing.
        out, _, _ = run_cli([LOG, "--no-summary", "--small-block", "1"])
        _, rows = parse_table(sections(out)["LAUNCHES"])
        self.assertEqual([r[""] for r in rows], ["", "", "", ""])

    def test_raising_the_threshold_flags_more(self):
        out, _, _ = run_cli([LOG, "--no-summary", "--small-block", "256"])
        _, rows = parse_table(sections(out)["LAUNCHES"])
        self.assertEqual([r[""] for r in rows], ["!", "!", "!", "!"])


class TestShortOptions(unittest.TestCase):
    """Every long option has a short form, and they agree."""

    PAIRS = [
        (["-d"], ["--diff"]),
        (["-a"], ["--all"]),
        (["-p", "rel"], ["--path", "rel"]),
        (["-r", "/home/u"], ["--root", "/home/u"]),
        (["-t", "transfers"], ["--type", "transfers"]),
        (["-f", "MOM_coms"], ["--file", "MOM_coms"]),
        (["-x", "MOM_coms"], ["--exclude-file", "MOM_coms"]),
        (["-F", "zonal"], ["--func", "zonal"]),
        (["-X", "zonal"], ["--exclude-func", "zonal"]),
        (["-V", "block_sum"], ["--variable", "block_sum"]),
        (["-Y", "block_sum"], ["--exclude-variable", "block_sum"]),
        (["-l", "742"], ["--line", "742"]),
        (["-m", "3"], ["--min-hits", "3"]),
        (["-n", "2"], ["--limit", "2"]),
        (["-G", "16"], ["--small-block", "16"]),
        (["-B", "128"], ["--tiny-bytes", "128"]),
        (["-g"], ["--only-small-block"]),
        (["-P"], ["--only-ping-pong"]),
        (["-v", "2"], ["--max-vars", "2"]),
        (["-o", "md"], ["--format", "md"]),
        (["-q"], ["--no-summary"]),
        (["-s"], ["--strict"]),
    ]

    def test_short_and_long_forms_parse_identically(self):
        for short, long in self.PAIRS:
            with self.subTest(option=long[0]):
                self.assertEqual(vars(naccrank.build_parser().parse_args(short)),
                                 vars(naccrank.build_parser().parse_args(long)))

    def test_every_optional_has_a_short_form(self):
        actions = [a for a in naccrank.build_parser()._actions
                   if a.option_strings and a.dest != "help"]
        missing = [a.dest for a in actions
                   if not any(o.startswith("-") and not o.startswith("--")
                              for o in a.option_strings)]
        self.assertEqual(missing, [])

    def test_short_forms_are_unique(self):
        shorts = [o for a in naccrank.build_parser()._actions
                  for o in a.option_strings
                  if len(o) == 2 and not o.startswith("--")]
        self.assertEqual(len(shorts), len(set(shorts)))

    def test_short_forms_work_end_to_end(self):
        long_out, _, _ = run_cli([LOG, "--no-summary", "--type", "transfers",
                                  "--max-vars", "1"])
        short_out, _, _ = run_cli([LOG, "-q", "-t", "transfers", "-v", "1"])
        self.assertEqual(short_out, long_out)

    def test_short_flags_can_be_bundled(self):
        bundled, _, _ = run_cli([LOG, "-qg"])
        spelled, _, _ = run_cli([LOG, "--no-summary", "--only-small-block"])
        self.assertEqual(bundled, spelled)


class TestPathOptions(unittest.TestCase):
    def files(self, argv):
        out, _, _ = run_cli([LOG, "--no-summary", "--type", "launch"] + argv)
        return [r["file"] for r in parse_table(sections(out)["LAUNCHES"])[1]]

    def test_filename_is_the_default(self):
        self.assertTrue(all("/" not in f for f in self.files([])))
        self.assertIn("MOM_coms.F90", self.files([]))

    def test_explicit_filename_matches_the_default(self):
        self.assertEqual(self.files(["--path", "filename"]), self.files([]))

    def test_full_path(self):
        self.assertTrue(all(f.startswith("/") for f in self.files(["--path", "full"])))

    def test_rel_strips_the_common_prefix(self):
        # Every fixture file sits in one directory, so 'rel' bottoms out at the
        # filename here; --root is what makes the distinction visible.
        self.assertEqual(self.files(["--path", "rel"]), self.files([]))
        files = self.files(["--path", "rel", "--root", "/home/u"])
        self.assertTrue(all(f.startswith("MOM6/src/core/") for f in files))

    def test_root_alone_implies_rel_mode(self):
        files = self.files(["--root", "/home/u/MOM6"])
        self.assertTrue(all(f.startswith("src/core/") for f in files))

    def test_path_wins_over_an_implied_root(self):
        files = self.files(["--root", "/home/u/MOM6", "--path", "full"])
        self.assertTrue(all(f.startswith("/home/u/") for f in files))

    def test_invalid_mode_is_rejected(self):
        with self.assertRaises(SystemExit):
            run_cli([LOG, "--path", "basename"])

    def test_mode_names_match_the_parser(self):
        self.assertEqual(naccrank.PATH_MODES, ("filename", "rel", "full"))

    def test_resolve_pathmode(self):
        resolve = naccrank.resolve_pathmode
        self.assertEqual(resolve(naccrank.build_parser().parse_args([])), "filename")
        self.assertEqual(
            resolve(naccrank.build_parser().parse_args(["-r", "/x"])), "rel")
        self.assertEqual(
            resolve(naccrank.build_parser().parse_args(["-r", "/x", "-p", "full"])),
            "full")


class TestDiffMode(unittest.TestCase):
    def write(self, text):
        fh = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        fh.write(text)
        fh.close()
        self.addCleanup(lambda: Path(fh.name).unlink(missing_ok=True))
        return fh.name

    LAUNCH = ("launch CUDA kernel file=/a/b.F90 function=f line=10 "
              "grid=<<<64,1,1>>> block=<<<128,1,1>>> shmem=0b\n")
    UPLOAD = ("upload CUDA data  file=/a/b.F90 function=g line=20 "
              "variable=v bytes=1024\n")

    def test_two_files_trigger_diff_mode(self):
        before = self.write(self.LAUNCH * 3)
        after = self.write(self.LAUNCH * 5)
        out, _, code = run_cli([before, after])
        self.assertEqual(code, 0)
        self.assertIn("DIFF (before -> after)", out)
        _, rows = parse_table(out)
        self.assertEqual(rows[0]["hits<"], "3")
        self.assertEqual(rows[0]["hits>"], "5")
        self.assertEqual(rows[0]["Δhits"], "+2")

    def test_added_and_removed_rows_are_marked(self):
        before = self.write(self.LAUNCH)
        after = self.write(self.LAUNCH + self.UPLOAD)
        out, _, _ = run_cli([before, after])
        _, rows = parse_table(out)
        marks = {r["kind"]: r[""] for r in rows}
        self.assertEqual(marks["upload"], "+")

        out, _, _ = run_cli([after, before])
        _, rows = parse_table(out)
        marks = {r["kind"]: r[""] for r in rows}
        self.assertEqual(marks["upload"], "-")

    def test_byte_deltas_are_signed(self):
        before = self.write(self.UPLOAD)
        after = self.write(self.UPLOAD * 3)
        out, _, _ = run_cli([before, after])
        _, rows = parse_table(out)
        self.assertEqual(rows[0]["Δbyt"], "+2,048")

    def test_unchanged_rows_are_hidden_unless_all(self):
        same = self.write(self.LAUNCH)
        other = self.write(self.LAUNCH)
        self.assertIn("(no differences)", run_cli([same, other])[0])
        out, _, _ = run_cli([same, other, "--all"])
        self.assertIn("DIFF", out)

    def test_geometry_changes_are_not_spurious_adds(self):
        # Diff keys on source line, so a regeometried kernel is one changed
        # row rather than an add plus a remove.
        before = self.write(self.LAUNCH)
        after = self.write(self.LAUNCH.replace("<<<64,1,1>>>", "<<<32,1,1>>>") * 2)
        out, _, _ = run_cli([before, after])
        _, rows = parse_table(out)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][""], "")

    def test_diff_flag_requires_two_files(self):
        with self.assertRaises(SystemExit) as ctx:
            run_cli([LOG, "--diff"])
        self.assertNotEqual(ctx.exception.code, 0)


class TestOutputFormats(unittest.TestCase):
    def test_markdown(self):
        out, _, _ = run_cli([LOG, "--format", "md"])
        self.assertIn("**Totals**", out)
        self.assertIn("| dir |", out)

    def test_text_is_the_default(self):
        self.assertIn("=" * 60, run_cli([LOG])[0])


class TestRobustness(unittest.TestCase):
    def test_strict_reports_noise_lines(self):
        _, err, _ = run_cli([LOG, "--strict", "--no-summary"])
        self.assertIn("whalo", err)

    def test_noise_is_silent_without_strict(self):
        _, err, _ = run_cli([LOG, "--no-summary"])
        self.assertEqual(err, "")

    def test_broken_pipe_exits_cleanly(self):
        proc = subprocess.run(
            f"{sys.executable} {SCRIPT} {LOG} | head -1",
            shell=True, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertNotIn("BrokenPipeError", proc.stderr)


if __name__ == "__main__":
    unittest.main()
