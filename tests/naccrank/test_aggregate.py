"""Grouping, byte accounting, ranking, and path display."""

import unittest

from . import naccrank, records, SAMPLE_LOG

PATH_MODES = naccrank.PATH_MODES


def sample_records():
    with open(SAMPLE_LOG) as fh:
        return list(naccrank.iter_records(fh))


class TestGrouping(unittest.TestCase):
    def setUp(self):
        self.groups, self.totals = naccrank.aggregate(
            sample_records(), naccrank.group_key)

    def test_totals(self):
        self.assertEqual(self.totals["launch"], 6)
        self.assertEqual(self.totals["upload"], 8)
        self.assertEqual(self.totals["download"], 2)
        self.assertEqual(self.totals["bytes_up"], 4 * 8388608 + 3 * 8 + 16)
        self.assertEqual(self.totals["bytes_down"], 56)

    def test_one_row_per_launch_config(self):
        # line 721 launched with grid=57 and grid=4: two rows, not one.
        rows = [a for k, a in self.groups.items()
                if a.sample["kind"] == "launch" and a.sample["line"] == "721"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(sorted(a.sample["grid"] for a in rows), ["4", "57"])

    def test_identical_configs_collapse(self):
        row = next(a for a in self.groups.values()
                   if a.sample["kind"] == "launch" and a.sample["line"] == "707")
        self.assertEqual(row.hits, 3)

    def test_upload_and_download_stay_separate_rows(self):
        # Same file/function, different direction -> distinct keys.
        kinds = {a.sample["kind"] for a in self.groups.values()}
        self.assertEqual(kinds, {"launch", "upload", "download"})
        self.assertEqual(len(self.groups), 8)

    def test_line_key_ignores_geometry(self):
        groups, _ = naccrank.aggregate(sample_records(), naccrank.line_key)
        row = next(a for a in groups.values()
                   if a.sample["kind"] == "launch" and a.sample["line"] == "721")
        self.assertEqual(row.hits, 2)


class TestByteAccounting(unittest.TestCase):
    def test_per_call_range_and_distinct_variables(self):
        # One source line moving several arrays of different sizes.
        text = "\n".join([
            "download CUDA data  file=/a/b.F90 function=f line=742 "
            "variable=block_sum(:) bytes=48",
            "download CUDA data  file=/a/b.F90 function=f line=742 "
            "variable=block_max_pos bytes=8",
            "download CUDA data  file=/a/b.F90 function=f line=742 "
            "variable=block_max_neg bytes=8",
        ])
        groups, _ = naccrank.aggregate(records(text), naccrank.group_key)
        agg = next(iter(groups.values()))
        self.assertEqual(agg.hits, 3)
        self.assertEqual(agg.total_bytes, 64)
        self.assertEqual((agg.min_bytes, agg.max_bytes), (8, 48))
        self.assertEqual(len(agg.variables), 3)

    def test_launch_tracks_smallest_block(self):
        # line_key is geometry-independent, so both launches land in one group
        # and the worst (smallest) block of the two is what is remembered.
        text = "\n".join([
            "launch CUDA kernel file=/a/b.F90 function=f line=1 grid=<<<64,1,1>>> "
            "block=<<<128,1,1>>> shmem=0b",
            "launch CUDA kernel file=/a/b.F90 function=f line=1 grid=<<<64,1,1>>> "
            "block=<<<8,1,1>>> shmem=0b",
        ])
        groups, _ = naccrank.aggregate(records(text), naccrank.line_key)
        agg = next(iter(groups.values()))
        self.assertEqual(agg.min_block, 8)
        self.assertEqual(agg.total_bytes, 0)


class TestInsightPredicates(unittest.TestCase):
    def make(self, sizes):
        text = "\n".join(
            f"upload CUDA data  file=/a/b.F90 function=f line=1 variable=v bytes={b}"
            for b in sizes)
        groups, _ = naccrank.aggregate(records(text), naccrank.group_key)
        return next(iter(groups.values()))

    def test_pingpong_needs_repeated_hits(self):
        # tiny but only moved once: not churn
        self.assertFalse(naccrank.is_pingpong(self.make([8]), 64))

    def test_pingpong_flags_repeated_tiny_transfers(self):
        self.assertTrue(naccrank.is_pingpong(self.make([8, 8]), 64))

    def test_pingpong_uses_the_largest_call(self):
        # one big call disqualifies the group even if the rest are tiny
        self.assertFalse(naccrank.is_pingpong(self.make([8, 8, 4096]), 64))

    def test_pingpong_threshold_is_inclusive(self):
        self.assertTrue(naccrank.is_pingpong(self.make([64, 64]), 64))
        self.assertFalse(naccrank.is_pingpong(self.make([65, 65]), 64))

    def launch(self, blocks):
        text = "\n".join(
            f"launch CUDA kernel file=/a/b.F90 function=f line=1 "
            f"grid=<<<512,1,1>>> block=<<<{b},1,1>>> shmem=0b" for b in blocks)
        groups, _ = naccrank.aggregate(records(text), naccrank.line_key)
        return next(iter(groups.values()))

    def test_small_block_flags_an_underfilled_warp(self):
        self.assertTrue(naccrank.is_small_block(self.launch([1]), 32))
        self.assertTrue(naccrank.is_small_block(self.launch([31]), 32))

    def test_small_block_threshold_is_exclusive(self):
        # 32 is exactly one warp, the smallest block that wastes no lanes.
        self.assertFalse(naccrank.is_small_block(self.launch([32]), 32))
        self.assertFalse(naccrank.is_small_block(self.launch([128]), 32))

    def test_small_block_uses_the_worst_launch(self):
        # One bad geometry taints the group even if the rest are fine.
        self.assertTrue(naccrank.is_small_block(self.launch([128, 1]), 32))

    def test_a_large_grid_does_not_rescue_a_small_block(self):
        # grid=512 block=1 is the case this insight exists for: plenty of
        # blocks, one thread each.
        self.assertTrue(naccrank.is_small_block(self.launch([1]), 32))

    def test_no_block_dimension_is_not_flagged(self):
        text = "launch CUDA kernel file=/a/b.F90 function=f line=1 grid=57"
        groups, _ = naccrank.aggregate(records(text), naccrank.line_key)
        self.assertFalse(naccrank.is_small_block(next(iter(groups.values())), 32))


class TestRanking(unittest.TestCase):
    def items(self, hits):
        out = []
        for i, h in enumerate(hits):
            agg = naccrank.Agg({"kind": "launch", "file": "/a/b.F90",
                                "function": "f", "line": str(i)})
            agg.hits = h
            out.append((i, agg))
        return out

    def test_sorted_hits_ascending_hottest_last(self):
        ordered = naccrank.sort_and_limit(self.items([5, 1, 9]), None)
        self.assertEqual([a.hits for _, a in ordered], [1, 5, 9])

    def test_limit_keeps_the_hottest_but_prints_ascending(self):
        ordered = naccrank.sort_and_limit(self.items([5, 1, 9]), 2)
        self.assertEqual([a.hits for _, a in ordered], [5, 9])

    def test_limit_larger_than_input_is_harmless(self):
        ordered = naccrank.sort_and_limit(self.items([5, 1]), 10)
        self.assertEqual(len(ordered), 2)

    def test_ties_break_on_location_not_arbitrarily(self):
        items = self.items([2, 2, 2])
        first = [a.sample["line"] for _, a in naccrank.sort_and_limit(items, None)]
        second = [a.sample["line"]
                  for _, a in naccrank.sort_and_limit(list(reversed(items)), None)]
        self.assertEqual(first, second)


class TestPathDisplay(unittest.TestCase):
    FILES = ["/home/u/MOM6/src/core/MOM_coms.F90",
             "/home/u/MOM6/src/core/MOM_continuity_PPM.F90",
             "/home/u/FMS2_gpu/mpp.F90"]

    def test_repo_relative_strips_common_directory(self):
        fn = naccrank.build_pathfn(self.FILES, "rel", None)
        self.assertEqual(fn(self.FILES[0]), "MOM6/src/core/MOM_coms.F90")
        self.assertEqual(fn(self.FILES[2]), "FMS2_gpu/mpp.F90")

    def test_single_distinct_file_falls_back_to_its_directory(self):
        # commonpath over N copies of one path returns the file itself, which
        # would strip the filename and leave an empty column.
        one = ["/home/u/MOM6/src/core/MOM_coms.F90"] * 5
        fn = naccrank.build_pathfn(one, "rel", None)
        self.assertEqual(fn(one[0]), "MOM_coms.F90")

    def test_no_files_at_all(self):
        fn = naccrank.build_pathfn([], "rel", None)
        self.assertEqual(fn(None), "?")

    def test_missing_path_renders_as_question_mark(self):
        for mode in PATH_MODES:
            fn = naccrank.build_pathfn(self.FILES, mode, None)
            self.assertEqual(fn(None), "?")

    def test_explicit_root(self):
        fn = naccrank.build_pathfn(self.FILES, "rel", "/home/u/MOM6")
        self.assertEqual(fn(self.FILES[0]), "src/core/MOM_coms.F90")

    def test_root_with_trailing_slash(self):
        fn = naccrank.build_pathfn(self.FILES, "rel", "/home/u/MOM6/")
        self.assertEqual(fn(self.FILES[0]), "src/core/MOM_coms.F90")

    def test_path_outside_the_root_is_left_alone(self):
        fn = naccrank.build_pathfn(self.FILES, "rel", "/home/u/MOM6")
        self.assertEqual(fn("/opt/nvidia/thing.F90"), "/opt/nvidia/thing.F90")

    def test_full_and_filename_modes(self):
        full = naccrank.build_pathfn(self.FILES, "full", None)
        base = naccrank.build_pathfn(self.FILES, "filename", None)
        self.assertEqual(full(self.FILES[0]), self.FILES[0])
        self.assertEqual(base(self.FILES[0]), "MOM_coms.F90")


if __name__ == "__main__":
    unittest.main()
