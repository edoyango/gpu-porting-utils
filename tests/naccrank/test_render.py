"""Table rendering: the merged transfers section, flags, formats."""

import unittest

from . import (naccrank, default_args, parse_table, records, run_cli,
               sections, table_headers, SAMPLE_LOG)


def sample_groups(key_fn=None):
    with open(SAMPLE_LOG) as fh:
        recs = list(naccrank.iter_records(fh))
    return naccrank.aggregate(recs, key_fn or naccrank.group_key)[0]


def pathfn():
    return naccrank.build_pathfn([], "filename", None)


class TestTransferSection(unittest.TestCase):
    """Uploads and downloads share one table, keyed by a direction column."""

    def setUp(self):
        text = naccrank.transfer_section(
            sample_groups(), pathfn(), default_args(), "text")
        self.title, self.rows = parse_table(text)

    def test_single_titled_section(self):
        self.assertEqual(self.title, "TRANSFERS")

    def test_holds_both_directions(self):
        self.assertEqual({r["dir"] for r in self.rows}, {"to", "from"})

    def test_upload_is_to_and_download_is_from(self):
        by_line = {r["line"]: r["dir"] for r in self.rows}
        self.assertEqual(by_line["700"], "to")    # upload
        self.assertEqual(by_line["740"], "to")    # upload
        self.assertEqual(by_line["742"], "from")  # download

    def test_directions_are_ranked_together_not_grouped(self):
        # Interleaved by hits: the download (2 hits) sorts between the 1-hit
        # and 3-hit uploads instead of sitting in a section of its own.
        self.assertEqual([r["dir"] for r in self.rows],
                         ["to", "from", "to", "to"])
        self.assertEqual([r["hits"] for r in self.rows], ["1", "2", "3", "4"])

    def test_hits_ascending_hottest_last(self):
        hits = [int(r["hits"]) for r in self.rows]
        self.assertEqual(hits, sorted(hits))

    def test_byte_columns(self):
        row = next(r for r in self.rows if r["line"] == "742")
        self.assertEqual(row["total"], "56B")
        self.assertEqual(row["per-call"], "8B-48B")
        self.assertEqual(row["#var"], "2")

    def test_uniform_per_call_size_renders_as_one_value(self):
        row = next(r for r in self.rows if r["line"] == "740")
        self.assertEqual(row["per-call"], "8B")

    def test_lists_the_variables_moved(self):
        row = next(r for r in self.rows if r["line"] == "700")
        self.assertEqual(row["variables"], "h(:,:,:)")

    def test_variables_are_sorted_and_deduplicated(self):
        # line 742 moves block_sum(:) and block_max_pos; line 740 moves
        # block_sum(:) three times but names it once.
        row = next(r for r in self.rows if r["line"] == "742")
        self.assertEqual(row["variables"], "block_max_pos, block_sum(:)")
        self.assertEqual(next(r for r in self.rows if r["line"] == "740")["variables"],
                         "block_sum(:)")

    def test_variable_count_still_matches_the_names(self):
        for row in self.rows:
            if row["#var"] != "-":
                self.assertEqual(int(row["#var"]),
                                 len(row["variables"].split(", ")))

    def test_missing_location_renders_as_question_marks(self):
        row = next(r for r in self.rows if r["file"] == "?")
        self.assertEqual((row["line"], row["function"]), ("?", "?"))

    def test_ping_pong_rows_are_flagged(self):
        flagged = {r["line"] for r in self.rows if r[""] == "!"}
        self.assertEqual(flagged, {"740", "742"})

    def test_suppressed_by_only_small_block(self):
        self.assertIsNone(naccrank.transfer_section(
            sample_groups(), pathfn(), default_args(["--only-small-block"]), "text"))

    def test_empty_input_yields_no_section(self):
        self.assertIsNone(naccrank.transfer_section(
            {}, pathfn(), default_args(), "text"))


class TestColumnOrder(unittest.TestCase):
    """Column order is a deliberate layout choice, so pin it.

    parse_table looks cells up by header name and cannot see a reordering;
    these read the printed order off the separator row instead.
    """

    def test_launch_columns(self):
        text = naccrank.launch_section(
            sample_groups(), pathfn(), default_args(), "text")
        self.assertEqual(table_headers(text),
                         ["", "hits", "model", "grid", "block", "shmem",
                          "file", "line", "function"])

    def test_transfer_columns(self):
        # Location first, then what moved; the variable names sit last because
        # they are the only unbounded-width column.
        text = naccrank.transfer_section(
            sample_groups(), pathfn(), default_args(), "text")
        self.assertEqual(table_headers(text),
                         ["", "hits", "file", "line", "function", "dir",
                          "total", "per-call", "#var", "variables"])

    def test_diff_columns(self):
        # Diffing a log against itself leaves no row added or removed, so the
        # +/- flag column renders at width 0 and drops out of the table.
        out, _, _ = run_cli([str(SAMPLE_LOG), str(SAMPLE_LOG), "-a", "-q"])
        self.assertEqual(table_headers(sections(out)["DIFF (before -> after)"]),
                         ["kind", "hits<", "hits>", "Δhits", "byt<",
                          "byt>", "Δbyt", "file", "line", "function"])

    def test_location_columns_are_ordered_the_same_everywhere(self):
        launch = naccrank.launch_section(
            sample_groups(), pathfn(), default_args(), "text")
        transfer = naccrank.transfer_section(
            sample_groups(), pathfn(), default_args(), "text")
        out, _, _ = run_cli([str(SAMPLE_LOG), str(SAMPLE_LOG), "-a", "-q"])
        diff = sections(out)["DIFF (before -> after)"]
        for text in (launch, transfer, diff):
            heads = table_headers(text)
            located = [h for h in heads if h in ("file", "line", "function")]
            self.assertEqual(located, ["file", "line", "function"])


class TestVariableFormatting(unittest.TestCase):
    NAMES = {"e", "d", "c", "b", "a"}

    def test_sorted_not_set_ordered(self):
        self.assertEqual(naccrank.fmt_variables(self.NAMES, 0), "a, b, c, d, e")

    def test_truncates_with_a_remainder_count(self):
        self.assertEqual(naccrank.fmt_variables(self.NAMES, 2), "a, b, +3")

    def test_limit_zero_means_no_truncation(self):
        self.assertEqual(naccrank.fmt_variables(self.NAMES, 0), "a, b, c, d, e")

    def test_limit_equal_to_count_does_not_add_a_tail(self):
        self.assertEqual(naccrank.fmt_variables(self.NAMES, 5), "a, b, c, d, e")

    def test_no_variables(self):
        # launches carry none, and so do transfers whose lines lacked variable=
        self.assertEqual(naccrank.fmt_variables(set(), 4), "-")

    def test_default_limit_is_four(self):
        self.assertEqual(default_args().max_vars, 4)


class TestLaunchSection(unittest.TestCase):
    def setUp(self):
        text = naccrank.launch_section(
            sample_groups(), pathfn(), default_args(), "text")
        self.title, self.rows = parse_table(text)

    def test_model_column_records_the_dialect(self):
        self.assertEqual({r["model"] for r in self.rows}, {"openacc", "openmp"})

    def test_small_block_rows_are_flagged(self):
        flagged = [r for r in self.rows if r[""] == "!"]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["block"], "1")

    def test_a_small_grid_is_not_flagged(self):
        # grid=4 block=128 is a perfectly good geometry; only the block
        # dimension says anything about how the parallelism was mapped.
        row = next(r for r in self.rows if r["grid"] == "4")
        self.assertEqual(row[""], "")

    def test_shared_memory_is_rendered_in_bytes(self):
        row = next(r for r in self.rows if r["grid"] == "57")
        self.assertEqual(row["shmem"], "2.0K")

    def test_suppressed_by_only_ping_pong(self):
        self.assertIsNone(naccrank.launch_section(
            sample_groups(), pathfn(), default_args(["--only-ping-pong"]), "text"))

    def test_summary_counts_the_added_launch(self):
        self.assertEqual(len(self.rows), 4)


class TestFormatting(unittest.TestCase):
    def test_human_bytes(self):
        self.assertEqual(naccrank.human_bytes(0), "0B")
        self.assertEqual(naccrank.human_bytes(48), "48B")
        self.assertEqual(naccrank.human_bytes(2048), "2.0K")
        self.assertEqual(naccrank.human_bytes(8388608), "8.0M")
        self.assertEqual(naccrank.human_bytes(None), "-")

    def test_fmt_int_uses_thousands_separators(self):
        self.assertEqual(naccrank.fmt_int(269648), "269,648")

    def test_text_table_pads_columns_to_a_common_width(self):
        out = naccrank.render_table(
            ["a", "bb"], [["xxxx", "y"]], ["l", "r"], "text").splitlines()
        self.assertEqual(len(out), 3)
        self.assertTrue(out[1].startswith("----"))
        self.assertIn("xxxx", out[2])

    def test_markdown_table_has_a_separator_row_with_alignments(self):
        out = naccrank.render_table(
            ["a", "b"], [["1", "2"]], ["l", "r"], "md").splitlines()
        self.assertEqual(out[0], "| a | b |")
        self.assertEqual(out[1], "| :--- | ---: |")
        self.assertEqual(out[2], "| 1 | 2 |")

    def test_markdown_transfer_section_keeps_the_dir_column(self):
        out = naccrank.transfer_section(
            sample_groups(), pathfn(), default_args(), "md")
        self.assertIn("| dir |", out.splitlines()[1])
        self.assertTrue(any("| from |" in l for l in out.splitlines()))

    def test_summary_counts_both_directions(self):
        with open(SAMPLE_LOG) as fh:
            _, totals = naccrank.aggregate(
                list(naccrank.iter_records(fh)), naccrank.group_key)
        out = naccrank.render_summary(totals, 8, "text")
        self.assertIn("launches:  6", out)
        self.assertIn("uploads:   8", out)
        self.assertIn("downloads: 2", out)
        self.assertIn("distinct rows: 8", out)


if __name__ == "__main__":
    unittest.main()
