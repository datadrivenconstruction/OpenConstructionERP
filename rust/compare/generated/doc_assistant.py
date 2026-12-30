"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_doc_assistant_answer": [
   {
    "project_id": "{shared}",
    "user_id": "4ecd1014-68ca-51b7-ad67-3dd4a2c2fa4a",
    "question": "0ü question shared",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.1,
    "locale": "en",
    "target_kind": "note",
    "target_id": "0ü target_id shared",
    "validation": "{}",
    "id": "1c37690c-ca78-5c3c-939e-c4e749651ed2",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "user_id": "62c04b10-0645-509e-ac73-5f76bff57fd0",
    "question": "1ü question shared",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": null,
    "validation": "{}",
    "id": "a11d3358-9db4-565a-8275-95525a3fe0dd",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "user_id": "88c4dd9d-0d7c-5e02-b2cf-819a19f82b8d",
    "question": "2ü question shared",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": "",
    "validation": "{}",
    "id": "3e612d26-647a-54d7-af46-6b72335963c6",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "user_id": "c921f4eb-4733-5030-803b-d8e0298f6766",
    "question": "3ü question shared",
    "answer": "3ü answer shared",
    "claims": "[]",
    "citations": "[]",
    "confidence": 12345.678,
    "locale": "3ü locale sh",
    "target_kind": "3ü target_kind share",
    "target_id": "3ü target_id shared",
    "validation": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "b9292c0c-31af-5668-be52-d33b946fceb0",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "user_id": "91f174ca-0fca-5008-a827-1aafd050efa9",
    "question": "4ü question shared",
    "answer": "4ü answer shared",
    "claims": "[]",
    "citations": "[]",
    "confidence": -2.5,
    "locale": "4ü locale sh",
    "target_kind": "4ü target_kind share",
    "target_id": "4ü target_id shared",
    "validation": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "cfe6db8a-6071-50d6-9966-d265ef52ae04",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "user_id": "b6613cb1-7b34-5040-9527-2946520f8065",
    "question": "0ü question own",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.1,
    "locale": "en",
    "target_kind": "note",
    "target_id": "0ü target_id own",
    "validation": "{}",
    "id": "666d644e-f623-554f-b591-8b70161d0e4a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "user_id": "b4f14e81-5da0-5ebb-886e-fca7973746b2",
    "question": "1ü question own",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": null,
    "validation": "{}",
    "id": "36ac4f26-6902-5e59-a2b6-95f736f40734",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "user_id": "d8cfe39e-810e-5bc6-a51a-2a6726a1a1b2",
    "question": "2ü question own",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": "",
    "validation": "{}",
    "id": "af3bda2e-cff8-5b78-a0c8-eacf81b4f7d3",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "user_id": "d25eb13b-025e-5eb0-9a0d-089211b19e48",
    "question": "3ü question own",
    "answer": "3ü answer own",
    "claims": "[]",
    "citations": "[]",
    "confidence": 12345.678,
    "locale": "3ü locale ow",
    "target_kind": "3ü target_kind own",
    "target_id": "3ü target_id own",
    "validation": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "188820ec-dc0f-5af6-a4f0-cac58639b2b5",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "user_id": "62d64a07-eee3-544a-9a0e-8e719408e4f9",
    "question": "4ü question own",
    "answer": "4ü answer own",
    "claims": "[]",
    "citations": "[]",
    "confidence": -2.5,
    "locale": "4ü locale ow",
    "target_kind": "4ü target_kind own",
    "target_id": "4ü target_id own",
    "validation": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "1862182f-a8e8-54c0-a7b0-ac2b5a3612dd",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "user_id": "71567693-cecb-55ec-b824-33b5040bd146",
    "question": "0ü question foreign",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.1,
    "locale": "en",
    "target_kind": "note",
    "target_id": "0ü target_id foreign",
    "validation": "{}",
    "id": "73a91e42-1284-5562-bd5b-6ec571b5c4d0",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "user_id": "5a8260c0-b163-5da2-af11-3283bddec5f6",
    "question": "1ü question foreign",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": null,
    "validation": "{}",
    "id": "02970ad4-5b8e-5751-a650-c430cd19d129",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "user_id": "3c9369c6-07fb-5880-bd9d-25e166c866fc",
    "question": "2ü question foreign",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": "",
    "validation": "{}",
    "id": "d8957f56-8c6f-5dfb-aa11-0a2ff6b3841f",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "user_id": "1ae12c49-0fd7-5c8c-9da6-e0896d69e850",
    "question": "3ü question foreign",
    "answer": "3ü answer foreign",
    "claims": "[]",
    "citations": "[]",
    "confidence": 12345.678,
    "locale": "3ü locale fo",
    "target_kind": "3ü target_kind forei",
    "target_id": "3ü target_id foreign",
    "validation": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "92ddcf1e-1aab-5b9e-9ad3-4b00b3f4833d",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "user_id": "e15cf81b-0ad5-5187-82c6-83f53672c254",
    "question": "4ü question foreign",
    "answer": "4ü answer foreign",
    "claims": "[]",
    "citations": "[]",
    "confidence": -2.5,
    "locale": "4ü locale fo",
    "target_kind": "4ü target_kind forei",
    "target_id": "4ü target_id foreign",
    "validation": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "1fd44537-474c-5782-bf4b-b9f340fa9a15",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "user_id": "4f93e51d-077e-547e-b128-465af230ea53",
    "question": "0ü question archived",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.1,
    "locale": "en",
    "target_kind": "note",
    "target_id": "0ü target_id archived",
    "validation": "{}",
    "id": "74e3b888-185f-5d72-86e0-bb76e1b36ddb",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "user_id": "481ad416-a174-570a-9600-9ae91ba319d6",
    "question": "1ü question archived",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": null,
    "validation": "{}",
    "id": "3403bee3-16ee-518b-8407-123585615bf9",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "user_id": "9ab98fae-8d55-5fb4-8de1-c26106491412",
    "question": "2ü question archived",
    "answer": "",
    "claims": "[]",
    "citations": "[]",
    "confidence": 0.0,
    "locale": "en",
    "target_kind": "note",
    "target_id": "",
    "validation": "{}",
    "id": "838f37cc-d7b7-511e-9ad0-3145da5b0d55",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "user_id": "ac1e518b-e741-5f6c-ac03-fc5aa2aa5116",
    "question": "3ü question archived",
    "answer": "3ü answer archived",
    "claims": "[]",
    "citations": "[]",
    "confidence": 12345.678,
    "locale": "3ü locale ar",
    "target_kind": "3ü target_kind archi",
    "target_id": "3ü target_id archived",
    "validation": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "5c1d4692-4f24-5042-96a8-9e53a70fae17",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "user_id": "fa0fe8fc-d62b-5d2c-9359-44dd4fe77b71",
    "question": "4ü question archived",
    "answer": "4ü answer archived",
    "claims": "[]",
    "citations": "[]",
    "confidence": -2.5,
    "locale": "4ü locale ar",
    "target_kind": "4ü target_kind archi",
    "target_id": "4ü target_id archived",
    "validation": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "af5054fb-0df1-5565-b917-a11fa0bf2d5f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ]
 },
 "cases": [
  {
   "name": "list_saved: all rows",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: offset = 0",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: offset = 2",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: offset = 1000",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: bad offset='-1'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad offset='x'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad offset='1.5'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad offset=''",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: limit = 1",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: limit = 2",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: limit = 200",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: bad limit='0'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad limit='201'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad limit='x'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad limit='1.5'",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: bad limit=''",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_saved: second page of one",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: behind the last page",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_saved: an unknown parameter",
   "path": "/api/v1/doc-assistant/saved?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
