# A list of available rules and their signatures can be found here: https://buck2.build/docs/prelude/globals/

genrule(
    name = "hello_world",
    out = "out.txt",
    cmd = "echo BUILT BY BUCK2> $OUT",
)

# The Python pin, as an input to toolchains//:uv_python (see toolchains/python.sh).
export_file(
    name = "pyproject.toml",
    src = "pyproject.toml",
    visibility = ["PUBLIC"],
)
