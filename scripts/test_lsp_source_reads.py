"""Source navigation reads current known files across semantic reuse and import errors."""
from pathlib import Path
import tempfile

from lsp_tokens import LspSession, default_server_path, initialize_session


def main():
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='dynlex current source ') as directory:
        root = Path(directory).resolve()
        helper = root / 'helper.dl'
        helper.write_bytes(b'answer means: 42\r\n')
        entry = root / 'main.dl'
        text = 'import ./helper.dl\n@intrinsic("discard", answer)\n'
        entry.write_text(text)
        session = LspSession(default_server_path(project), root, False, False)
        try:
            initialize_session(session, root)
            session.notify('textDocument/didOpen', {'textDocument': {
                'uri': entry.as_uri(), 'languageId': 'dynlex', 'version': 1, 'text': text}})

            def read():
                return session.request('dynlex/readDocument', {'uri': helper.as_uri()})

            assert read() == helper.read_bytes().decode()
            latest = 'answer means: 42 # café λ on disk\r\n'
            helper.write_bytes(latest.encode())
            session.notify('textDocument/didChange', {'textDocument': {'uri': entry.as_uri(), 'version': 2},
                'contentChanges': [{'text': text.replace('discard", answer)', 'discard", answer) # refresh')} ]})
            assert read() == latest, 'Semantic reuse returned an older authored snapshot'
            session.notify('textDocument/didChange', {'textDocument': {'uri': entry.as_uri(), 'version': 3},
                'contentChanges': [{'text': text + 'import ./missing.dl\n'}]})
            assert read() == latest, 'An unrelated missing import hid a known source file'
            helper.unlink()
            assert read() is None, 'A deleted source file returned stale text'
            unrelated = root / 'unimported.dl'
            unrelated.write_text('private means: 99\n')
            assert session.request('dynlex/readDocument', {'uri': unrelated.as_uri()}) is None
        finally:
            session.close()
    print('Source reads preserve current bytes, known partial imports and the imported-file boundary.')


if __name__ == '__main__':
    main()
