# Pinned Apache Ossie schema

`ossie-schema.json` is an unchanged copy of `core-spec/ossie-schema.json` from
[apache/ossie](https://github.com/apache/ossie) at commit
`d168c31c3295a4b8d01e6061d6ad8b7ea8a99fcc` (specification version `0.3.0.dev0`).

The tests in `tests/sdr/test_ossie_validation.py` validate the output of
`--format ossie` against it. The same commit is pinned in
`src/aa_auto_sdr/sdr/ossie.py` (`OSSIE_SPEC_COMMIT`). When the pin moves,
replace this file from the new commit.

The file is licensed under the Apache License, Version 2.0
(<https://www.apache.org/licenses/LICENSE-2.0>). Copyright belongs to the
Apache Software Foundation and the Apache Ossie contributors.
