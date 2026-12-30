"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_webhook_leads_source": [
   {
    "project_id": "{shared}",
    "name": "0ü name shared",
    "slug": "0ü slug shared",
    "auth_method": "api_key",
    "secret_hash": "",
    "ip_allowlist": "[]",
    "is_active": true,
    "rate_limit_per_min": 7,
    "default_lead_source": "web",
    "created_by": "b272ed36-c822-597e-ad80-e9887b1f7d9f",
    "id": "496bf21f-1793-5ca2-beb9-6699af478dbd",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": null,
    "name": "1ü name shared",
    "slug": "1ü slug shared",
    "auth_method": "api_key",
    "secret_hash": "",
    "ip_allowlist": "[]",
    "is_active": false,
    "rate_limit_per_min": 0,
    "default_lead_source": "web",
    "created_by": null,
    "id": "5facd60c-39c1-5ebc-93dc-f005c3197b3e",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "2ü name shared",
    "slug": "2ü slug shared",
    "auth_method": "api_key",
    "secret_hash": "",
    "ip_allowlist": "[]",
    "is_active": true,
    "rate_limit_per_min": 0,
    "default_lead_source": "web",
    "created_by": "0af8566f-a0a1-5780-9137-363def410f53",
    "id": "4dee0d60-ed62-52ba-b82b-90158a54fef6",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "3ü name shared",
    "slug": "3ü slug shared",
    "auth_method": "3ü auth_method s",
    "secret_hash": "3ü secret_hash shared",
    "ip_allowlist": "[\"b\", \"ä\", \"\"]",
    "is_active": false,
    "rate_limit_per_min": 2147483647,
    "default_lead_source": "3ü default_lead_source shared",
    "created_by": "79067257-c85b-5506-b121-07a4d6c6fd9d",
    "id": "670fe79f-4d8d-5ec3-a018-ebd07c2677e2",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "4ü name shared",
    "slug": "4ü slug shared",
    "auth_method": "4ü auth_method s",
    "secret_hash": "4ü secret_hash shared",
    "ip_allowlist": "[]",
    "is_active": true,
    "rate_limit_per_min": -3,
    "default_lead_source": "4ü default_lead_source shared",
    "created_by": "a533b144-1ca7-5dce-a522-301e1568e254",
    "id": "ab387474-018f-55ef-886b-61e9fd94407e",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_webhook_leads_log": [
   {
    "source_id": "496bf21f-1793-5ca2-beb9-6699af478dbd",
    "source_slug": "",
    "received_at": "0ü received_at shared",
    "remote_ip": "",
    "status": "rejected",
    "http_status": 7,
    "payload": "{}",
    "error_message": "",
    "created_lead_id": "0a6f6540-5886-5532-ac98-fbb4ef8889c7",
    "id": "bde207d2-8713-5f00-befb-a547e846a177",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "source_id": null,
    "source_slug": "",
    "received_at": null,
    "remote_ip": "",
    "status": "rejected",
    "http_status": 0,
    "payload": "{}",
    "error_message": "",
    "created_lead_id": null,
    "id": "d71b0f58-9e8e-59d3-a890-3159858163eb",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "source_id": "4dee0d60-ed62-52ba-b82b-90158a54fef6",
    "source_slug": "",
    "received_at": "",
    "remote_ip": "",
    "status": "rejected",
    "http_status": 0,
    "payload": "{}",
    "error_message": "",
    "created_lead_id": "ac3adb96-5565-5360-beb3-8fe501fe495b",
    "id": "bd8e2ef9-b20b-54d0-bbca-4f0952b6d581",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "source_id": "670fe79f-4d8d-5ec3-a018-ebd07c2677e2",
    "source_slug": "3ü source_slug shared",
    "received_at": "3ü received_at shared",
    "remote_ip": "3ü remote_ip shared",
    "status": "3ü status shared",
    "http_status": 2147483647,
    "payload": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "error_message": "3ü error_message shared",
    "created_lead_id": "1ac24f49-c16b-5874-96bf-351b165cf7b1",
    "id": "844b8cf6-e5b6-53c5-8727-ae7fe3a39d99",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "source_id": "ab387474-018f-55ef-886b-61e9fd94407e",
    "source_slug": "4ü source_slug shared",
    "received_at": "4ü received_at shared",
    "remote_ip": "4ü remote_ip shared",
    "status": "4ü status shared",
    "http_status": -3,
    "payload": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "error_message": "4ü error_message shared",
    "created_lead_id": "b0cfdf01-b4d8-5958-8847-b92149f00747",
    "id": "9cd2de77-6363-5481-8fec-a168f5b3659b",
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
   "name": "list_sources: all rows",
   "path": "/api/v1/webhook-leads/sources/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: is_active on",
   "path": "/api/v1/webhook-leads/sources/?is_active=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: is_active off",
   "path": "/api/v1/webhook-leads/sources/?is_active=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: bad is_active='nothing'",
   "path": "/api/v1/webhook-leads/sources/?is_active=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad is_active=''",
   "path": "/api/v1/webhook-leads/sources/?is_active=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: offset = 0",
   "path": "/api/v1/webhook-leads/sources/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: offset = 2",
   "path": "/api/v1/webhook-leads/sources/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: offset = 1000",
   "path": "/api/v1/webhook-leads/sources/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: bad offset='-1'",
   "path": "/api/v1/webhook-leads/sources/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad offset='x'",
   "path": "/api/v1/webhook-leads/sources/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad offset='1.5'",
   "path": "/api/v1/webhook-leads/sources/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad offset=''",
   "path": "/api/v1/webhook-leads/sources/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: limit = 1",
   "path": "/api/v1/webhook-leads/sources/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: limit = 2",
   "path": "/api/v1/webhook-leads/sources/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: limit = 200",
   "path": "/api/v1/webhook-leads/sources/?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: bad limit='0'",
   "path": "/api/v1/webhook-leads/sources/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad limit='201'",
   "path": "/api/v1/webhook-leads/sources/?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad limit='x'",
   "path": "/api/v1/webhook-leads/sources/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad limit='1.5'",
   "path": "/api/v1/webhook-leads/sources/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: bad limit=''",
   "path": "/api/v1/webhook-leads/sources/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_sources: second page of one",
   "path": "/api/v1/webhook-leads/sources/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: behind the last page",
   "path": "/api/v1/webhook-leads/sources/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_sources: an unknown parameter",
   "path": "/api/v1/webhook-leads/sources/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: all rows",
   "path": "/api/v1/webhook-leads/logs/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: source_id of a row",
   "path": "/api/v1/webhook-leads/logs/?source_id=496bf21f-1793-5ca2-beb9-6699af478dbd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: source_id of nothing",
   "path": "/api/v1/webhook-leads/logs/?source_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: bad source_id='nothing'",
   "path": "/api/v1/webhook-leads/logs/?source_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad source_id=''",
   "path": "/api/v1/webhook-leads/logs/?source_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: status = 'rejected'",
   "path": "/api/v1/webhook-leads/logs/?status=rejected",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: status = 'ü'",
   "path": "/api/v1/webhook-leads/logs/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: status = 'no such text'",
   "path": "/api/v1/webhook-leads/logs/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: status = '%'",
   "path": "/api/v1/webhook-leads/logs/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: status = ''",
   "path": "/api/v1/webhook-leads/logs/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: offset = 0",
   "path": "/api/v1/webhook-leads/logs/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: offset = 2",
   "path": "/api/v1/webhook-leads/logs/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: offset = 1000",
   "path": "/api/v1/webhook-leads/logs/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: bad offset='-1'",
   "path": "/api/v1/webhook-leads/logs/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad offset='x'",
   "path": "/api/v1/webhook-leads/logs/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad offset='1.5'",
   "path": "/api/v1/webhook-leads/logs/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad offset=''",
   "path": "/api/v1/webhook-leads/logs/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: limit = 1",
   "path": "/api/v1/webhook-leads/logs/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: limit = 2",
   "path": "/api/v1/webhook-leads/logs/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: limit = 200",
   "path": "/api/v1/webhook-leads/logs/?limit=200",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: bad limit='0'",
   "path": "/api/v1/webhook-leads/logs/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad limit='201'",
   "path": "/api/v1/webhook-leads/logs/?limit=201",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad limit='x'",
   "path": "/api/v1/webhook-leads/logs/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad limit='1.5'",
   "path": "/api/v1/webhook-leads/logs/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: bad limit=''",
   "path": "/api/v1/webhook-leads/logs/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_logs: second page of one",
   "path": "/api/v1/webhook-leads/logs/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: behind the last page",
   "path": "/api/v1/webhook-leads/logs/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_logs: an unknown parameter",
   "path": "/api/v1/webhook-leads/logs/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
