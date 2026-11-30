"""Equivalent file spellings share imported contexts and unsaved editor content."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from lsp_tokens import LspSession, default_server_path, initialize_session


def main():
    project = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix='dynlex file identity ') as directory:
        root = Path(directory).resolve()
        physical = root / 'physical'
        physical.mkdir()
        alias = root / 'linked'
        if os.name == 'nt':
            subprocess.run([os.environ['COMSPEC'], '/d', '/c', 'mklink', '/J', str(alias), str(physical)],
                           capture_output=True, text=True, check=True)
        else:
            alias.symlink_to(physical, target_is_directory=True)
        helper = physical / 'helper.dl'
        original = 'answer means: 42\r\n'
        helper.write_bytes(original.encode())
        entry = physical / 'main.dl'
        text = 'import ./helper.dl\n@intrinsic("discard", answer)\n'
        entry.write_text(text)
        uri, helper_uri, alias_uri = (alias / entry.name).as_uri(), helper.as_uri(), (alias / helper.name).as_uri()
        session = LspSession(default_server_path(project), root, False, False)
        try:
            initialize_session(session, root)

            def open_document(document_uri, content):
                session.notify('textDocument/didOpen', {'textDocument': {
                    'uri': document_uri, 'languageId': 'dynlex', 'version': 1, 'text': content}})

            def read(document_uri):
                return session.request('dynlex/readDocument', {'uri': document_uri})

            def value(expected):
                hover = session.request('textDocument/hover', {'textDocument': {'uri': uri},
                    'position': {'line': 1, 'character': text.splitlines()[1].index('answer') + 1}})
                assert str(expected) in json.dumps(hover), hover

            open_document(uri, text)
            assert read(entry.as_uri()) == text, 'An open main document lost its equivalent URI'
            assert read(alias_uri) == original
            assert read(helper_uri) == original, 'The physical URI lost its imported context'
            # Opening identical content reuses the prior semantic context, whose
            # source still has the authored alias. Every editor view must match it.
            open_document(helper_uri, original)
            open_document(alias_uri, original)
            session.notify('textDocument/didClose', {'textDocument': {'uri': alias_uri}})
            assert session.request('textDocument/semanticTokens/full', {
                'textDocument': {'uri': helper_uri}})['data']
            assert session.request('textDocument/documentSymbol', {'textDocument': {'uri': helper_uri}})
            session.request('textDocument/completion', {'textDocument': {'uri': helper_uri},
                                                       'position': {'line': 0, 'character': 3}})
            for document_uri, expected in ((helper_uri, 43), (alias_uri, 44)):
                if document_uri == alias_uri:
                    open_document(alias_uri, original)
                changed = original.replace('42', str(expected))
                session.notify('textDocument/didChange', {'textDocument': {'uri': document_uri, 'version': 2},
                                                         'contentChanges': [{'text': changed}]})
                assert read(alias_uri) == changed
                assert read(helper_uri) == changed
                value(expected)
                session.notify('textDocument/didClose', {'textDocument': {'uri': document_uri}})
                assert read(helper_uri) == original
                value(42)
        finally:
            session.close()
    print('Imported aliases preserve physical-file lookup, tokens, symbols, completions and unsaved edits.')


if __name__ == '__main__':
    main()
