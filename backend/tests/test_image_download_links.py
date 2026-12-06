"""Exercise image-only temporary capabilities using synthetic files, never private media."""

import ast
import asyncio
import hashlib
import hmac
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[1] / 'open_webui'


class HTTPException(Exception):
    def __init__(self, status_code, detail):
        self.status_code = status_code
        super().__init__(detail)


class FileResponse:
    def __init__(self, path, media_type, headers):
        self.path, self.media_type = path, media_type
        self.headers = {key.lower(): value for key, value in headers.items()}


class APIRouter:
    def get(self, *args, **kwargs):
        return lambda fn: fn


def load_functions(path, names, namespace):
    nodes = [
        n
        for n in ast.parse((ROOT / path).read_text(encoding='utf-8')).body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names
    ]
    module = ast.Module(
        body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *nodes],
        type_ignores=[],
    )
    exec(compile(ast.fix_missing_locations(module), str(path), 'exec'), namespace)


class ImageDownloadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ns = dict(
            hashlib=hashlib,
            hmac=hmac,
            time=time,
            WEBUI_SECRET_KEY='test-only-secret',
            IMAGE_DOWNLOAD_TTL=3600,
            urlencode=urlencode,
        )
        load_functions(
            'utils/images/download_links.py',
            {'image_download_signature', 'verify_image_download', 'create_image_download_link'},
            self.ns,
        )

    def test_file_owner_expiry_and_signature_are_bound(self):
        expires = int(time.time()) + 3600
        sig = self.ns['image_download_signature']('file', 'owner', expires)
        verify = self.ns['verify_image_download']
        self.assertTrue(verify('file', 'owner', expires, sig))
        for file, owner, exp, token in [
            ('other', 'owner', expires, sig),
            ('file', 'other', expires, sig),
            ('file', 'owner', expires + 1, sig),
            ('file', 'owner', expires, 'bad'),
        ]:
            self.assertFalse(verify(file, owner, exp, token))
        with patch.object(time, 'time', return_value=expires):
            self.assertFalse(verify('file', 'owner', expires, sig))

    async def test_absolute_url_prefers_configured_public_address(self):
        get = AsyncMock(return_value='https://chat.example/subpath/')
        self.ns['Config'] = SimpleNamespace(get=get)
        request = SimpleNamespace(
            base_url='http://127.0.0.1:8080/',
            app=SimpleNamespace(url_path_for=lambda name, **kw: '/api/v1/files/file/download/image'),
        )
        result = await self.ns['create_image_download_link'](request, 'file', 'owner')
        parsed = urlparse(result['download_url'])
        self.assertEqual(parsed.netloc, 'chat.example')
        self.assertEqual(parsed.path, '/subpath/api/v1/files/file/download/image')
        query = parse_qs(parsed.query)
        self.assertTrue(
            self.ns['verify_image_download']('file', 'owner', int(query['expires'][0]), query['signature'][0])
        )
        get.return_value = ''
        self.assertTrue(
            (await self.ns['create_image_download_link'](request, 'file', 'owner'))['download_url'].startswith(
                request.base_url
            )
        )

    async def test_route_serves_only_signed_image_without_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'synthetic.png'
            path.write_bytes(b'synthetic-fixture')
            file = SimpleNamespace(user_id='owner', path=str(path), meta={'content_type': 'image/png'})
            self.ns.update(
                router=APIRouter(),
                Depends=lambda _: None,
                get_async_session=None,
                Files=SimpleNamespace(get_file_by_id=AsyncMock(return_value=file)),
                Storage=SimpleNamespace(get_file=lambda value: value),
                asyncio=asyncio,
                Path=Path,
                FileResponse=FileResponse,
                HTTPException=HTTPException,
            )
            load_functions('routers/files.py', {'download_image_with_signature'}, self.ns)
            expires = int(time.time()) + 3600
            sig = self.ns['image_download_signature']('file', 'owner', expires)
            route = self.ns['download_image_with_signature']
            response = await route('file', expires, sig)
            self.assertEqual(response.media_type, 'image/png')
            self.assertEqual(response.headers['cache-control'], 'private, no-store')
            for file_id, signature in [('other', sig), ('file', 'invalid')]:
                with self.assertRaises(HTTPException):
                    await route(file_id, expires, signature)
            file.meta = {'content_type': 'text/plain'}
            with self.assertRaises(HTTPException):
                await route('file', expires, sig)

            file.meta = {'content_type': 'image/svg+xml'}
            with self.assertRaises(HTTPException):
                await route('file', expires, sig)

    async def test_renewal_checks_file_permissions_and_uses_actual_owner(self):
        import json

        source = ast.parse((ROOT / 'tools/builtin.py').read_text(encoding='utf-8'))
        fn = next(n for n in source.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'get_image_download_url')
        fn.body = [n for n in fn.body if not isinstance(n, (ast.Import, ast.ImportFrom))]
        file = SimpleNamespace(user_id='owner', path='fixture.png', meta={'content_type': 'image/png'})
        permission = AsyncMock(return_value=False)
        create = AsyncMock(return_value={'download_url': 'https://test/temporary'})
        ns = dict(
            Files=SimpleNamespace(get_file_by_id=AsyncMock(return_value=file)),
            JSONCodec=json,
            has_access_to_file=permission,
            UserModel=lambda **kwargs: SimpleNamespace(**kwargs),
            create_image_download_link=create,
        )
        module = ast.Module(
            body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), fn],
            type_ignores=[],
        )
        exec(compile(ast.fix_missing_locations(module), 'renewal', 'exec'), ns)
        renew = ns['get_image_download_url']
        denied = json.loads(await renew('file', object(), {'id': 'other', 'role': 'user'}))
        self.assertIn('error', denied)
        create.assert_not_awaited()
        result = json.loads(await renew('/api/v1/files/file/content', object(), {'id': 'owner', 'role': 'user'}))
        self.assertIn('download_url', result)
        self.assertEqual(create.await_args.args[1:], ('file', 'owner'))


if __name__ == '__main__':
    unittest.main()
