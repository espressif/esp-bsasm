# esp-bsasm — the BitScrambler assembler

`esp-bsasm` assembles programs written for the Espressif BitScrambler instruction set. It translates `.bsasm` source files into the `.bsbin` binary format loaded by BitScrambler hardware.

The assembler is a standalone Python package. It is not tied to a particular software framework or host application; ESP-IDF is one of its consumers.

## Installation

From PyPI, for command-line and library use:

```console
python -m pip install esp-bsasm
```

Optional extras (installable from PyPI):

| Extra | Contents | Install |
| --- | --- | --- |
| `lsp` | pygls and lsprotocol for the language server | `pip install "esp-bsasm[lsp]"` |

Development dependency groups (PEP 735, in a source checkout):

| Group | Contents | Install |
| --- | --- | --- |
| `test` | pytest, pytest-cov, and the language-server deps (so LSP tests run) | `pip install -e . --group test` |
| `dev` | commitizen (Espressif rules) for version bumps and changelogs | `pip install -e . --group dev` |

`--group` requires pip 25.1 or newer.

### Installing from a source checkout

Clone the repository and install in editable mode with the extras or groups you need:

```console
git clone <this repository>
cd esp-bsasm
python -m pip install -e ".[lsp]" --group test
```

A plain `pip install -e .` (no extras) is enough for the command line and the Python API. Editable mode points the installation at your working tree, so code and grammar changes take effect without reinstalling.

To install from source without editable mode (for example to try an unmerged branch as-is):

```console
python -m pip install "esp-bsasm[lsp] @ file:///path/to/esp-bsasm"
```

Verify the installation:

```console
bsasm --help
bsasm --version
python -c "import bsasm; print(bsasm.__version__)"
```

## Command-line usage

```console
bsasm compile PROGRAM.bsasm [OUTPUT.bsbin] [--enable-extra-inst NAME[,NAME...]]
```

If the output path is omitted, the assembler replaces the `.bsasm` suffix with `.bsbin`.

Extra instructions are off by default. Pass the names the target supports with `--enable-extra-inst`. Several names go in one option, separated by commas (`--enable-extra-inst addcti,other`); repeating the option means the same thing. One name enables a family of mnemonics: `addcti` enables `ADDCTIA`, `ADDCTIB` and their `H`/`L` forms. Names are matched case-insensitively. An unknown name is rejected with the list of valid names, and an extra instruction that was not enabled is an error.

Keywords and identifiers are case-insensitive: `CFG`, `Cfg` and `cfg` are the same keyword. The original spelling is kept in token text for diagnostics and editor features, so labels and messages never lose their casing.

You can also invoke the command through Python:

```console
python -m bsasm compile PROGRAM.bsasm [OUTPUT.bsbin] [--enable-extra-inst NAME[,NAME...]]
```

The command exits with status 2 when the source cannot be assembled and reports diagnostics with one-based line and column locations.

The same package also installs a source formatter:

```console
bsasm format PROGRAM.bsasm                       # update in place
bsasm format --check PROGRAM.bsasm other.bsasm    # report status only
bsasm format --diff PROGRAM.bsasm                  # show the patch
bsasm format --check --diff PROGRAM.bsasm          # both: patch + exit 1
bsasm format - < PROGRAM.bsasm > out.bsasm         # stdin/stdout filter
```

With no options, `format` rewrites files in place. The two flags produce a report instead and never write files:

- `--check` reports status on stderr and exits 1 if any file would change.
- `--diff` prints a unified diff; it combines with `--check` so CI can show the patch and still fail.

The diff is colored when stdout is a terminal and plain when piped or when `NO_COLOR` is set (`FORCE_COLOR=1` overrides detection); long lines are never wrapped. Every input file is processed even when others fail: good files are still reformatted, and each problem is reported with its file name. Syntax-invalid files are left untouched and reported with status 2. Summary and per-file status messages go to stderr.

An input name of `-` means standard input, following the long-standing Unix convention (`cat -`, `grep -`, …). Click only lets that literal through (`click.Path(allow_dash=True)`); bsasm itself reads stdin and writes the formatted result to stdout, which is the natural output of a filter. Use `bsasm format - < in.bsasm > out.bsasm` to format to a different file without touching the original.

Formatting is canonical: labels, `cfg` and `lut` stay at column zero, instructions are indented one level, and a column-zero comment block introducing an instruction is indented with it — comments heading a label, `cfg` or `lut`, and notes inside a multi-line bundle stay at column zero. Trailing comments align at column 32, and blank lines are collapsed to at most one. A blank line is added only around bundles that span several physical lines; consecutive one-line bundles keep their original spacing. Original keyword casing, labels, number spellings and comments are preserved. The style can be changed with `--indent-width` (default 4), `--comment-column` (default eight times the indent width) and `--tabs`; the language server uses the editor's `tabSize` and `insertSpaces` settings.

## Python API

```python
import bsasm

program = bsasm.assemble(source_text, ['addcti'])
binary = bsasm.encode(program)
formatted = bsasm.format_source(source_text, bsasm.FormatOptions(indent_width=2))
```

`source_text` is a BitScrambler assembly program. The second argument, `enabled_extra_inst`, is a collection of names for the extra instructions the target supports (see `bsasm.isa.OPTIONAL_INSTRUCTION_GROUPS`). Each name enables one family of mnemonics. Names are matched case-insensitively, and the default is an empty collection. An unknown name raises `AssemblerError`. An extra instruction that was not enabled raises `AssemblerErrors`. The returned `binary` is the contents of a `.bsbin` file.

Invalid sources raise `bsasm.AssemblerErrors`; its `errors` attribute holds every individual `AssemblerSyntaxError` with its source location — the same full set the CLI reports.

## Editor support (VS Code)

A VS Code extension in [`editors/vscode/`](editors/vscode/) provides live diagnostics, semantic highlighting, whole-document formatting, a document outline of labels, go-to-definition and find-references on jump targets, and completion for mnemonics, source bits and cfg keys. Diagnostics, formatting, highlighting and navigation all come from this package's parser and analyzer - the same code `bsasm` uses - so they cannot drift from the assembler. Both the CLI and the editor report every error they can recover: the CLI prints each diagnostic on its own line, the editor shows them all at once. The editor does not know the target chip and treats every instruction as available. The assembler is what rejects extra instructions the target did not enable.

Coloring and diagnostics appear only after the language server starts. If `esp-bsasm[lsp]` is missing from the interpreter in `bsasm.python`, the file stays plain text; the server log is under *Output* → *BitScrambler Assembly Language Server*.

The server is available through the same entry point as the other commands: `bsasm lsp` or `python -m bsasm lsp`.

To set it up from a source checkout:

1. Install the package with the language-server extra:

   ```console
   python -m pip install -e ".[lsp]"
   ```

2. Build and install the extension (requires Node.js):

   ```console
   cd editors/vscode
   npm install
   npm run package
   code --install-extension esp-bsasm-<version>.vsix
   ```

3. Point the extension at the interpreter that has the package installed. It launches `python -m bsasm lsp` with the `bsasm.python` setting (default `python`). In VS Code settings:

   ```json
   "bsasm.python": "/path/to/python-with-esp-bsasm"
   ```

4. Open a `.bsasm` file. Expect live diagnostics for syntax errors, colored mnemonics, source bits, comments and numbers, the label outline in the outline view, completion while typing, and F12 navigation from a jump target to its label.

## Documentation

For the language reference, BitScrambler programming model, and binary format, see the [ESP32-C5 Technical Reference Manual — BitScrambler](https://documentation.espressif.com/esp32-c5_technical_reference_manual_en.pdf) and the [ESP-IDF BitScrambler programming guide](https://docs.espressif.com/projects/esp-idf/en/latest/esp32c5/api-reference/peripherals/bitscrambler.html).

## Development

Set up a development environment once (`--group` requires pip 25.1 or newer):

```console
python -m pip install -e . --group test --group dev
pre-commit install
```

The grammar is defined in [`BitScrambler.g4`](BitScrambler.g4). Generated ANTLR sources are committed under `src/bsasm/generated/`, so using the package does not require Java or ANTLR to be installed.

After changing the grammar, regenerate the parser with:

```console
python regenerate.py
```

To verify that the generated files are up to date:

```console
python regenerate.py --check
```

Run the test suite with:

```console
python -m pytest
```

The tests include the BitScrambler corpus and command-line coverage. Each corpus program is assembled and compared byte-for-byte against a golden `.bsbin` compiled by ESP-IDF's reference `bsasm.py`, so any change to the encoded binary is caught. Linting and formatting run through the installed pre-commit hooks on every commit.

## Advanced development: changing the grammar

The grammar is the single source of truth for the syntax of the BitScrambler language. Keep it free of target-language actions and semantic predicates so that it remains a portable ANTLR grammar.

When adding a keyword token, define it before `NAME` because equal-length lexer matches are resolved in favor of the first rule, and add the keyword to the `identifier` rule when labels with that spelling must remain valid, such as `loopa:` or `jmp set`. Write keyword tokens as lowercase literals (`CFG : 'cfg' ;`): the grammar sets `caseInsensitive = true`, so ANTLR folds case into the generated ATN at generation time. Do not spell out `[aA][bB]`-style fragments — they are redundant and were removed.

Keep glued constructs as single lexer tokens when whitespace is not allowed; for example, `AUX_CMP` represents `bl<=o0` and `REL_OPERAND` represents `l0+a`. Write their letters as lowercase too and let `caseInsensitive` handle uppercase forms. A content statement occupies one line, and a comma always introduces another sub-instruction rather than acting as a dangling separator.

After changing `BitScrambler.g4`, run `python regenerate.py`, commit the generated files under `src/bsasm/generated/`, and add or update tests before submitting the change.

## Advanced development: adding an instruction

1. Add the mnemonic token, parser rule, operand shape, `subInstr` alternative, and `identifier` entry in `BitScrambler.g4`.
2. Regenerate the parser with `python regenerate.py` and commit the generated files.
3. Add the corresponding statement dataclass to `src/bsasm/model.py`.
4. Add a `visitSub*` method to `src/bsasm/builder.py`; for A/B/H/L variants, update the mnemonic-to-counter-and-halves mapping.
5. Handle the new statement in `src/bsasm/sema.py`. If the opcode is an extra instruction, register its name in `OPTIONAL_OPCODES` in `src/bsasm/isa.py`.
6. Update `src/bsasm/encoder.py` only when the instruction introduces a genuinely new hardware opcode pattern; the existing opcode base table already covers the standard opcode families.
7. Add or update tests under `tests/`. When the instruction affects the binary corpus, add a `.bsasm` source and regenerate its golden `.bsbin` with `python tests/make_golden.py /path/to/esp-idf/tools/bsasm.py`.
8. Update `src/bsasm/lsp.py`: add the mnemonic to `_MNEMONIC_TOKENS` (highlighting and completion derive from that list) and `_HOVER_DOCS`.

## Advanced development: adding a configuration key

1. Add the key and its value spellings to the grammar and add a `cfgStmt` alternative.
2. Add the key to the appropriate model enum, together with a dedicated value enum when necessary.
3. Add an explicit `visitCfgStmt` alternative in `src/bsasm/builder.py`; an unhandled alternative should fail loudly rather than fall through to another key.
4. Add the corresponding handling to `_collect_cfg` in `src/bsasm/sema.py` and preserve byte-identical defaults for existing programs.
5. Update `src/bsasm/encoder.py` only when the configuration value is represented in the `.bsbin` header.
6. Add regression tests under `tests/`.
7. Update `src/bsasm/lsp.py`: add the key/value tokens to `_CFG_KEY_TOKENS` / `_CFG_VALUE_TOKENS` and `_HOVER_DOCS`.

## Package structure

The assembler processes a program through these stages:

```text
source text -> parser -> semantic analysis -> binary encoder -> .bsbin
```

The public API is exposed by `bsasm`. The command-line entry point is `bsasm.cli`, and the generated parser implementation is an internal detail.

## Compatibility

The binary encoder targets the BitScrambler binary format used by Espressif hardware. The test corpus covers supported instruction forms, configuration values, LUT encodings, and binary header fields. Changes to the grammar or encoder should preserve the existing binary format unless a corresponding hardware-format change is intended.
