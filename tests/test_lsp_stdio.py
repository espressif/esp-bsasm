# SPDX-FileCopyrightText: 2026 Espressif Systems (Shanghai) CO LTD
# SPDX-License-Identifier: Apache-2.0
"""Drive the language server over stdio exactly like an editor would.

tests/test_lsp.py exercises the pure helpers; this module exercises the
pygls handlers themselves through a real ``python -m bsasm lsp`` process,
so protocol-level mistakes (wrong params types, misframed replies) fail
here instead of only in an editor.
"""

import contextlib
import json
import queue
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import pytest

from bsasm.formatting import format_source

REPO = Path(__file__).resolve().parent.parent
TESTCASE = Path(__file__).resolve().parent / 'testcases' / 'eof_on_downstream.bsasm'
URI = TESTCASE.as_uri()
START_TIMEOUT = 15.0


class Server:
    """A spawned bsasm language server with framed JSON-RPC helpers."""

    def __init__(self) -> None:
        self.process = subprocess.Popen(
            # vscode-languageclient appends --stdio for stdio transport.
            [sys.executable, '-m', 'bsasm', 'lsp', '--stdio'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=REPO,
        )
        stdin = self.process.stdin
        stdout = self.process.stdout
        stderr = self.process.stderr
        assert stdin is not None
        assert stdout is not None
        assert stderr is not None
        self.stdin: IO[bytes] = stdin
        self.stdout: IO[bytes] = stdout
        self.stderr: IO[bytes] = stderr
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self.stderr_lines: list[str] = []
        self._threads = [
            threading.Thread(target=self._drain_stderr, daemon=True),
            threading.Thread(target=self._reader, daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def _drain_stderr(self) -> None:
        for line in iter(self.stderr.readline, b''):
            self.stderr_lines.append(line.decode())

    def _reader(self) -> None:
        while True:
            line = self.stdout.readline()
            if not line:
                break
            if line.lower().startswith(b'content-length:'):
                length = int(line.split(b':', 1)[1])
                while self.stdout.readline() not in (b'\r\n', b'\n'):
                    pass  # skip remaining headers (Content-Type etc.)
                message: dict[str, Any] = json.loads(self.stdout.read(length))
                self.messages.put(message)

    def send(self, message: dict[str, Any]) -> None:
        body = json.dumps(message).encode()
        self.stdin.write(f'Content-Length: {len(body)}\r\n\r\n'.encode() + body)
        self.stdin.flush()

    def request(self, req_id: int, method: str, params: dict[str, Any]) -> Any:
        self.send({'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params})
        while True:
            message: dict[str, Any] = self.messages.get(timeout=START_TIMEOUT)
            if message.get('id') == req_id:
                assert 'error' not in message, f'{method} errored: {message["error"]}'
                return message['result']
            self.messages.put(message)  # keep notifications for wait_diagnostics

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self.send({'jsonrpc': '2.0', 'method': method, 'params': params})

    def wait_diagnostics(self) -> dict[str, Any]:
        while True:
            message: dict[str, Any] = self.messages.get(timeout=START_TIMEOUT)
            if message.get('method') == 'textDocument/publishDiagnostics':
                params: dict[str, Any] = message['params']
                return params

    def close(self) -> None:
        # Closing stdin makes the server exit; the reader threads then hit EOF
        # on their own, so joining them before closing the remaining pipes
        # avoids racing a readline() on a closed file.
        self.stdin.close()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        for thread in self._threads:
            thread.join(timeout=5)
        for stream in (self.stdout, self.stderr):
            with contextlib.suppress(OSError):
                stream.close()


@pytest.fixture
def server() -> Iterator[Server]:
    server = Server()
    yield server
    server.close()


def assert_server_clean(server: Server) -> None:
    logged = ''.join(server.stderr_lines)
    assert 'Error in server' not in logged
    assert 'Traceback' not in logged


def test_stdio_server_round_trip(server: Server) -> None:
    good = TESTCASE.read_text()
    result = server.request(1, 'initialize', {'processId': None, 'rootUri': None, 'capabilities': {}})
    capabilities = result['capabilities']
    assert capabilities['positionEncoding'] == 'utf-16'
    assert capabilities['semanticTokensProvider']['full']
    assert capabilities['documentFormattingProvider'] is True
    assert ' ' in capabilities['completionProvider']['triggerCharacters']
    server.notify('initialized', {})

    server.notify(
        'textDocument/didOpen', {'textDocument': {'uri': URI, 'languageId': 'bsasm', 'version': 1, 'text': good}}
    )
    diagnostics = server.wait_diagnostics()
    assert diagnostics['uri'] == URI
    assert diagnostics['version'] == 1
    assert diagnostics['diagnostics'] == []

    server.notify(
        'textDocument/didChange',
        {'textDocument': {'uri': URI, 'version': 2}, 'contentChanges': [{'text': good + 'bogus_op\n'}]},
    )
    diagnostics = server.wait_diagnostics()
    assert diagnostics['version'] == 2
    assert diagnostics['diagnostics'], 'a broken line must produce diagnostics'

    # Semantic errors surface on syntactically clean documents: an undefined
    # jump target comes straight from the analyzer.
    server.notify(
        'textDocument/didChange',
        {'textDocument': {'uri': URI, 'version': 3}, 'contentChanges': [{'text': 'jmp nowhere\n'}]},
    )
    diagnostics = server.wait_diagnostics()
    assert diagnostics['version'] == 3
    assert diagnostics['diagnostics'], 'undefined jump target must produce diagnostics'
    assert 'Label not found' in diagnostics['diagnostics'][0]['message']

    server.notify(
        'textDocument/didChange', {'textDocument': {'uri': URI, 'version': 4}, 'contentChanges': [{'text': good}]}
    )
    diagnostics = server.wait_diagnostics()
    assert diagnostics['version'] == 4
    assert diagnostics['diagnostics'] == []

    # Regression: DidSaveTextDocumentParams.text_document is a
    # TextDocumentIdentifier (uri only) - the handler must read the
    # workspace copy, not params.text_document.text.
    server.notify('textDocument/didSave', {'textDocument': {'uri': URI}})
    diagnostics = server.wait_diagnostics()
    assert diagnostics['version'] == 4
    assert diagnostics['diagnostics'] == []

    tokens = server.request(2, 'textDocument/semanticTokens/full', {'textDocument': {'uri': URI}})
    assert tokens['data']

    # Find the key from the document rather than hardcoding a line: the
    # corpus files are canonical-formatted and may not start with a blank.
    cfg_line = next(index for index, text in enumerate(good.splitlines()) if 'eof_on' in text)
    hover = server.request(
        5, 'textDocument/hover', {'textDocument': {'uri': URI}, 'position': {'line': cfg_line, 'character': 5}}
    )
    assert hover is not None
    assert 'eof_on' in hover['contents']['value']

    completion = server.request(
        3, 'textDocument/completion', {'textDocument': {'uri': URI}, 'position': {'line': 0, 'character': 0}}
    )
    items = completion['items'] if isinstance(completion, dict) else completion
    assert len(items) >= 7  # the mnemonic set at the start of an empty line

    # Context-aware: after 'cfg ' only cfg keys, never instruction mnemonics.
    cfg_completion = server.request(
        6, 'textDocument/completion', {'textDocument': {'uri': URI}, 'position': {'line': cfg_line, 'character': 4}}
    )
    cfg_items = cfg_completion['items'] if isinstance(cfg_completion, dict) else cfg_completion
    cfg_labels = {item['label'] for item in cfg_items}
    assert {'prefetch', 'eof_on', 'lut_width_bits'} <= cfg_labels
    assert 'loopa' not in cfg_labels
    assert 'upstream' not in cfg_labels

    symbols = server.request(4, 'textDocument/documentSymbol', {'textDocument': {'uri': URI}})
    assert isinstance(symbols, list)
    assert all('range' in sym and 'selectionRange' in sym for sym in symbols)

    # Deliberately unformatted buffer so the server has something to fix,
    # independent of how the corpus file on disk is formatted.
    unformatted_source = 'main:\nwrite\t8\n'
    server.notify(
        'textDocument/didChange',
        {'textDocument': {'uri': URI, 'version': 5}, 'contentChanges': [{'text': unformatted_source}]},
    )
    server.wait_diagnostics()
    formatting = server.request(
        8,
        'textDocument/formatting',
        {
            'textDocument': {'uri': URI},
            'options': {'tabSize': 4, 'insertSpaces': True},
        },
    )
    assert len(formatting) == 1
    assert formatting[0]['newText'] == format_source(unformatted_source)
    assert formatting[0]['range']['start'] == {'line': 0, 'character': 0}

    # Jump-target navigation over the wire. Switch to a document with a label
    # and a jump to it, then resolve the usage and list all references.
    nav_source = 'main:\n    loopa 2 1 main\n'
    server.notify(
        'textDocument/didChange',
        {'textDocument': {'uri': URI, 'version': 6}, 'contentChanges': [{'text': nav_source}]},
    )
    server.wait_diagnostics()

    definition = server.request(
        7, 'textDocument/definition', {'textDocument': {'uri': URI}, 'position': {'line': 1, 'character': 14}}
    )
    assert definition == [
        {
            'uri': URI,
            'range': {
                'start': {'line': 0, 'character': 0},
                'end': {'line': 0, 'character': 4},
            },
        }
    ]

    references = server.request(
        9,
        'textDocument/references',
        {
            'textDocument': {'uri': URI},
            'position': {'line': 0, 'character': 0},
            'context': {'includeDeclaration': True},
        },
    )
    assert references == [
        {
            'uri': URI,
            'range': {
                'start': {'line': 0, 'character': 0},
                'end': {'line': 0, 'character': 4},
            },
        },
        {
            'uri': URI,
            'range': {
                'start': {'line': 1, 'character': 14},
                'end': {'line': 1, 'character': 18},
            },
        },
    ]

    # Closing a document clears its diagnostics in the client.
    server.notify(
        'textDocument/didChange',
        {'textDocument': {'uri': URI, 'version': 7}, 'contentChanges': [{'text': 'jmp nowhere\n'}]},
    )
    assert server.wait_diagnostics()['diagnostics']
    server.notify('textDocument/didClose', {'textDocument': {'uri': URI}})
    closed_diagnostics = server.wait_diagnostics()
    assert closed_diagnostics['uri'] == URI
    assert closed_diagnostics['diagnostics'] == []

    assert server.request(10, 'shutdown', {}) is None
    assert_server_clean(server)


def test_stdio_server_utf8_position_encoding(server: Server) -> None:
    result = server.request(
        1,
        'initialize',
        {
            'processId': None,
            'rootUri': None,
            'capabilities': {'general': {'positionEncodings': ['utf-8']}},
        },
    )
    assert result['capabilities']['positionEncoding'] == 'utf-8'
    server.notify('initialized', {})

    source = '    # 🙂'
    server.notify(
        'textDocument/didOpen',
        {'textDocument': {'uri': URI, 'languageId': 'bsasm', 'version': 1, 'text': source}},
    )
    assert server.wait_diagnostics()['diagnostics'] == []

    tokens = server.request(2, 'textDocument/semanticTokens/full', {'textDocument': {'uri': URI}})
    # '# 🙂' is 6 UTF-8 code units starting at column 4.
    assert tokens['data'][:3] == [0, 4, 6]

    formatting = server.request(
        3,
        'textDocument/formatting',
        {
            'textDocument': {'uri': URI},
            'options': {'tabSize': 4, 'insertSpaces': True},
        },
    )
    assert len(formatting) == 1
    assert formatting[0]['range']['end'] == {'line': 0, 'character': 10}

    assert server.request(4, 'shutdown', {}) is None
    assert_server_clean(server)
