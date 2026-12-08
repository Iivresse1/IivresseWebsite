from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fastapi import FastAPI
from fastapi.testclient import TestClient

from service.auth.accounts import Auth, Registration
from service.auth.routes import router


class UserDirectoryTest(TestCase):
    @classmethod
    def setUpClass(cls):
        db = Path(cls.enterClassContext(TemporaryDirectory())) / 'accounts.db'
        app = FastAPI()
        app.state.auth = cls.auth = Auth(db)
        app.include_router(router)
        cls.client = cls.enterClassContext(TestClient(app))
        cls.accounts = {}
        for username in ('a-abababac', 'ababac-tail', 'ababac', 'strasse'):
            cls.accounts[username] = cls.auth.register(Registration(
                username=username, password='test-password',
                email=f'{username}@example.com', code='123456',
            ))

    def test_directory_search_ranks_exact_then_paginates_literal_substrings(self):
        path = '/api/auth/users/search'
        self.assertEqual(self.client.get(path, params={'q': 'ababac'}).status_code, 401)
        token, _ = self.accounts['ababac']
        headers = {'Cookie': f'{self.auth.cookie_name}={token}'}

        for offset, usernames, has_more in (
            (0, ('ababac', 'a-abababac'), True),
            (2, ('ababac-tail',), False),
            (4, (), False),
        ):
            with self.subTest(offset=offset):
                response = self.client.get(path, headers=headers, params={
                    'q': '  ABABAC  ', 'offset': offset, 'limit': 2,
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {
                    'users': [
                        {'user_id': self.accounts[name][1]['user_id'], 'username': name}
                        for name in usernames
                    ],
                    'offset': offset, 'limit': 2, 'has_more': has_more,
                })

        self.assertEqual(self.client.get(path, params={'q': '  '}, headers=headers).json()['users'], [])
        self.assertEqual(self.client.get(path, params={'q': '%'}, headers=headers).json()['users'], [])
        self.assertEqual(
            self.client.get(path, params={'q': 'Straße'}, headers=headers).json()['users'],
            [{'user_id': self.accounts['strasse'][1]['user_id'], 'username': 'strasse'}],
        )
        self.assertEqual(
            self.client.get(path, params={'q': 'ababac', 'limit': 51}, headers=headers).status_code, 422,
        )

    def test_directory_lookup_uses_current_website_session(self):
        token, _ = self.accounts['strasse']
        user = self.accounts['ababac'][1]
        path = f"/api/auth/users/{user['user_id']}"
        headers = {'Cookie': f'{self.auth.cookie_name}={token}'}

        self.assertEqual(self.client.get(path).status_code, 401)
        response = self.client.get(path, headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'user_id': user['user_id'], 'username': 'ababac'})
        self.assertEqual(self.client.get(f"/api/auth/users/{'0' * 64}", headers=headers).status_code, 404)

        login = self.client.post('/api/auth/login', headers=headers, json={
            'username': 'ababac-tail', 'password': 'test-password',
        })
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.client.get(path, headers=headers).status_code, 401)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.client.post('/api/auth/logout')
        self.assertEqual(self.client.get(path).status_code, 401)
