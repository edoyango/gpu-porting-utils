"""Parsing of the two NV_ACC_NOTIFY dialects."""

import io
import unittest

from . import naccrank, records

ACC_LAUNCH = (
    "launch CUDA kernel  file=/home/u/MOM6/src/core/MOM_coms.F90 "
    "function=increment_block_ints line=721 device=0 threadid=1 num_gangs=57 "
    "num_workers=1 vector_length=128 grid=57 block=128 shared memory=2048"
)

OMP_LAUNCH = (
    "launch CUDA kernel file=/home/u/MOM6/src/core/MOM_continuity_PPM.F90 "
    "function=zonal_mass_flux line=707 device=0 host-threadid=0 num_teams=63 "
    "thread_limit=0 kernelname=nvkernel_zonal_mass_flux__F1L707_2_ "
    "grid=<<<63,1,1>>> block=<<<128,1,1>>> shmem=0b"
)

DOWNLOAD = (
    "download CUDA data  file=/home/u/MOM6/src/core/MOM_coms.F90 "
    "function=increment_block_ints line=742 device=0 threadid=1 "
    "variable=block_sum(:) bytes=48"
)


class TestParseLaunch(unittest.TestCase):
    def test_openacc_dialect(self):
        rec = naccrank.parse_line(ACC_LAUNCH)
        self.assertEqual(rec["kind"], "launch")
        self.assertEqual(rec["model"], "openacc")
        self.assertEqual(rec["function"], "increment_block_ints")
        self.assertEqual(rec["line"], "721")
        self.assertEqual(rec["grid"], "57")
        self.assertEqual(rec["block"], "128")

    def test_shared_memory_key_contains_a_space(self):
        # 'shared memory=2048' must be joined before tokenizing, or the value
        # is lost and shmem comes back None.
        rec = naccrank.parse_line(ACC_LAUNCH)
        self.assertEqual(rec["shmem"], 2048)

    def test_openmp_dialect(self):
        rec = naccrank.parse_line(OMP_LAUNCH)
        self.assertEqual(rec["model"], "openmp")
        self.assertEqual(rec["shmem"], 0)
        self.assertEqual(rec["kernelname"],
                         "nvkernel_zonal_mass_flux__F1L707_2_")

    def test_cuda_triples_are_normalized(self):
        rec = naccrank.parse_line(OMP_LAUNCH)
        self.assertEqual(rec["grid"], "63")
        self.assertEqual(rec["block"], "128")

    def test_dialect_detected_without_num_teams(self):
        # Any one of num_teams/kernelname/shmem/<<< is enough.
        line = ("launch CUDA kernel file=/a/b.F90 function=f line=1 device=0 "
                "grid=<<<8,1,1>>> block=<<<64,1,1>>>")
        self.assertEqual(naccrank.parse_line(line)["model"], "openmp")


class TestParseTransfer(unittest.TestCase):
    def test_download(self):
        rec = naccrank.parse_line(DOWNLOAD)
        self.assertEqual(rec["kind"], "download")
        self.assertEqual(rec["variable"], "block_sum(:)")
        self.assertEqual(rec["bytes"], 48)

    def test_upload_without_source_location(self):
        # Module descriptors carry no file=/function=/line=.
        line = ("upload CUDA data  device=0 threadid=1 "
                "variable=_mom_coms_21 bytes=16")
        rec = naccrank.parse_line(line)
        self.assertEqual(rec["kind"], "upload")
        self.assertIsNone(rec["file"])
        self.assertIsNone(rec["function"])
        self.assertIsNone(rec["line"])
        self.assertEqual(rec["bytes"], 16)

    def test_missing_bytes_defaults_to_zero(self):
        line = "upload CUDA data  device=0 variable=x"
        self.assertEqual(naccrank.parse_line(line)["bytes"], 0)


class TestNonNotifyLines(unittest.TestCase):
    def test_noise_line_is_not_a_record(self):
        self.assertIsNone(
            naccrank.parse_line("whalo = 4, ehalo = 4, shalo = 4, nhalo = 4"))

    def test_blank_and_unrelated_lines(self):
        self.assertIsNone(naccrank.parse_line(""))
        self.assertIsNone(naccrank.parse_line("launching something else"))

    def test_verb_must_be_followed_by_CUDA(self):
        self.assertIsNone(naccrank.parse_line("upload complete"))

    def test_iter_records_skips_noise(self):
        text = ACC_LAUNCH + "\nwhalo = 4\n" + DOWNLOAD + "\n"
        self.assertEqual([r["kind"] for r in records(text)],
                         ["launch", "download"])

    def test_strict_warns_on_unparsed_nonblank_lines(self):
        import contextlib

        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            list(naccrank.iter_records(io.StringIO("whalo = 4\n\n"), strict=True))
        self.assertIn("unparsed line 1", err.getvalue())
        # the blank line is not reported
        self.assertEqual(err.getvalue().count("unparsed"), 1)


class TestScalarHelpers(unittest.TestCase):
    def test_norm_dim_collapses_unit_trailing_dims(self):
        self.assertEqual(naccrank.norm_dim("<<<63,1,1>>>"), "63")

    def test_norm_dim_keeps_real_multidim(self):
        self.assertEqual(naccrank.norm_dim("<<<8,2,1>>>"), "8,2,1")

    def test_norm_dim_passes_plain_integers_through(self):
        self.assertEqual(naccrank.norm_dim(" 57 "), "57")

    def test_norm_dim_tolerates_spaces_in_triples(self):
        self.assertEqual(naccrank.norm_dim("<<< 8 , 2 , 1 >>>"), "8,2,1")

    def test_first_dim(self):
        self.assertEqual(naccrank.first_dim("8,2,1"), 8)
        self.assertEqual(naccrank.first_dim("57"), 57)
        self.assertIsNone(naccrank.first_dim(""))
        self.assertIsNone(naccrank.first_dim("-"))

    def test_norm_bytes_strips_unit_suffix(self):
        self.assertEqual(naccrank.norm_bytes("0b"), 0)
        self.assertEqual(naccrank.norm_bytes("2048"), 2048)
        self.assertEqual(naccrank.norm_bytes(" 4096b "), 4096)
        self.assertEqual(naccrank.norm_bytes("none"), 0)

    def test_digit_prefix(self):
        self.assertEqual(naccrank.digit_prefix("128abc"), 128)
        self.assertEqual(naccrank.digit_prefix("0"), 0)
        self.assertIsNone(naccrank.digit_prefix(""))
        self.assertIsNone(naccrank.digit_prefix("b128"))


class TestFieldExtraction(unittest.TestCase):
    """`field` reads k=v tokens by anchored search rather than tokenizing."""

    LINE = ("launch CUDA kernel file=/a/b.F90 function=f line=707 "
            "num_teams=63 grid=<<<63,1,1>>> shmem=0b")

    def test_reads_a_value(self):
        self.assertEqual(naccrank.field(self.LINE, " line="), "707")
        self.assertEqual(naccrank.field(self.LINE, " file="), "/a/b.F90")

    def test_absent_key_is_none_not_empty(self):
        # None and "" mean different things upstream: absent vs present-but-empty
        self.assertIsNone(naccrank.field(self.LINE, " variable="))
        self.assertEqual(naccrank.field("upload CUDA data  variable= x", " variable="),
                         "")

    def test_last_token_runs_to_end_of_line(self):
        self.assertEqual(naccrank.field(self.LINE, " shmem="), "0b")

    def test_key_only_matches_at_a_token_boundary(self):
        # 'line=' must not be found inside 'vector_length=' or a variable name,
        # which is what the leading space in the key guards against.
        line = ("upload CUDA data  file=/a/b.F90 function=f "
                "variable=my_line=thing bytes=8")
        self.assertIsNone(naccrank.field(line, " line="))

    def test_shared_memory_key_contains_a_space(self):
        acc = ("launch CUDA kernel  file=/a/b.F90 line=721 grid=57 block=128 "
               "shared memory=2048")
        self.assertEqual(naccrank.field(acc, " shared memory="), "2048")


if __name__ == "__main__":
    unittest.main()
