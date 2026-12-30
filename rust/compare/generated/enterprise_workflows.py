"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_workflows_approval": [
   {
    "project_id": "{shared}",
    "entity_type": "0ü entity_type shared",
    "name": "0ü name shared",
    "description": "0ü description shared",
    "steps": "[]",
    "is_active": true,
    "metadata": "{}",
    "id": "999f9b8e-3f49-5e43-849e-c6cdec3bb77e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": null,
    "entity_type": "1ü entity_type shared",
    "name": "1ü name shared",
    "description": null,
    "steps": "[]",
    "is_active": false,
    "metadata": "{}",
    "id": "66112f97-92be-544b-a6d8-67061a1c3f44",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "entity_type": "2ü entity_type shared",
    "name": "2ü name shared",
    "description": "",
    "steps": "[]",
    "is_active": true,
    "metadata": "{}",
    "id": "ab1fe862-3e5e-51a5-9333-15bfd69f81dd",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "entity_type": "3ü entity_type shared",
    "name": "3ü name shared",
    "description": "3ü description shared",
    "steps": "[]",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "72139d26-5646-5dd4-aa48-edbb26717eb7",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "entity_type": "4ü entity_type shared",
    "name": "4ü name shared",
    "description": "4ü description shared",
    "steps": "[]",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "ce41dbaa-e30d-5be1-86b9-253e55136cd9",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_workflows_request": [
   {
    "workflow_id": "999f9b8e-3f49-5e43-849e-c6cdec3bb77e",
    "entity_type": "0ü entity_type shared",
    "entity_id": "0ü entity_id shared",
    "current_step": 7,
    "status": "pending",
    "requested_by": "c91fdd91-90cc-55af-a8ad-4ecf7dc2074d",
    "decided_by": "b0c4dc28-1740-50d1-bd32-d3295e52a386",
    "decided_at": "0ü decided_at shared",
    "decision_notes": "0ü decision_notes shared",
    "metadata": "{}",
    "id": "a10e05df-9c6f-5cd5-be99-2f0d9c77b480",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "workflow_id": "66112f97-92be-544b-a6d8-67061a1c3f44",
    "entity_type": "1ü entity_type shared",
    "entity_id": "1ü entity_id shared",
    "current_step": 0,
    "status": "pending",
    "requested_by": "97367c2a-e6b7-59f5-aa10-00eee160371b",
    "decided_by": null,
    "decided_at": null,
    "decision_notes": null,
    "metadata": "{}",
    "id": "e9d9424b-1348-54cb-9ef1-3e37d185d79a",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "workflow_id": "ab1fe862-3e5e-51a5-9333-15bfd69f81dd",
    "entity_type": "2ü entity_type shared",
    "entity_id": "2ü entity_id shared",
    "current_step": 0,
    "status": "pending",
    "requested_by": "134d3901-0e52-5b93-a98e-aa4444408e5f",
    "decided_by": "ef8d4a60-ca77-53d5-9ef1-a61023e5ad78",
    "decided_at": "",
    "decision_notes": "",
    "metadata": "{}",
    "id": "310bd44a-d817-5030-aca3-05b0f85b6092",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "workflow_id": "72139d26-5646-5dd4-aa48-edbb26717eb7",
    "entity_type": "3ü entity_type shared",
    "entity_id": "3ü entity_id shared",
    "current_step": 2147483647,
    "status": "3ü status shared",
    "requested_by": "01c7725d-96cc-5ada-86b4-8efb411b64de",
    "decided_by": "fc90635c-30a3-592d-865d-44780550e49a",
    "decided_at": "3ü decided_at shared",
    "decision_notes": "3ü decision_notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "46e15dd6-2002-5c27-b8bf-fcdb133dbb47",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "workflow_id": "ce41dbaa-e30d-5be1-86b9-253e55136cd9",
    "entity_type": "4ü entity_type shared",
    "entity_id": "4ü entity_id shared",
    "current_step": -3,
    "status": "4ü status shared",
    "requested_by": "ff54a02a-b8ec-5cbb-95c1-c218c7bff384",
    "decided_by": "fd05a65b-6d7f-524b-800d-9eb96666cb89",
    "decided_at": "4ü decided_at shared",
    "decision_notes": "4ü decision_notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "046d680c-ff3e-50c3-9f72-e85f474713be",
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
   "name": "list_approval_requests: all rows",
   "path": "/api/v1/enterprise-workflows/requests/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: workflow_id of a row",
   "path": "/api/v1/enterprise-workflows/requests/?workflow_id=999f9b8e-3f49-5e43-849e-c6cdec3bb77e",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: workflow_id of nothing",
   "path": "/api/v1/enterprise-workflows/requests/?workflow_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: bad workflow_id='nothing'",
   "path": "/api/v1/enterprise-workflows/requests/?workflow_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad workflow_id=''",
   "path": "/api/v1/enterprise-workflows/requests/?workflow_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: entity_type = '0ü entity_type shared'",
   "path": "/api/v1/enterprise-workflows/requests/?entity_type=0%C3%BC%20entity_type%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: entity_type = 'ü'",
   "path": "/api/v1/enterprise-workflows/requests/?entity_type=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: entity_type = 'no such text'",
   "path": "/api/v1/enterprise-workflows/requests/?entity_type=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: entity_type = '%'",
   "path": "/api/v1/enterprise-workflows/requests/?entity_type=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: entity_type = ''",
   "path": "/api/v1/enterprise-workflows/requests/?entity_type=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: status = 'pending'",
   "path": "/api/v1/enterprise-workflows/requests/?status=pending",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: status = 'ü'",
   "path": "/api/v1/enterprise-workflows/requests/?status=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: status = 'no such text'",
   "path": "/api/v1/enterprise-workflows/requests/?status=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: status = '%'",
   "path": "/api/v1/enterprise-workflows/requests/?status=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: status = ''",
   "path": "/api/v1/enterprise-workflows/requests/?status=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: offset = 0",
   "path": "/api/v1/enterprise-workflows/requests/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: offset = 2",
   "path": "/api/v1/enterprise-workflows/requests/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: offset = 1000",
   "path": "/api/v1/enterprise-workflows/requests/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: bad offset='-1'",
   "path": "/api/v1/enterprise-workflows/requests/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad offset='x'",
   "path": "/api/v1/enterprise-workflows/requests/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad offset='1.5'",
   "path": "/api/v1/enterprise-workflows/requests/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad offset=''",
   "path": "/api/v1/enterprise-workflows/requests/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: limit = 1",
   "path": "/api/v1/enterprise-workflows/requests/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: limit = 2",
   "path": "/api/v1/enterprise-workflows/requests/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: limit = 100",
   "path": "/api/v1/enterprise-workflows/requests/?limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: bad limit='0'",
   "path": "/api/v1/enterprise-workflows/requests/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad limit='101'",
   "path": "/api/v1/enterprise-workflows/requests/?limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad limit='x'",
   "path": "/api/v1/enterprise-workflows/requests/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad limit='1.5'",
   "path": "/api/v1/enterprise-workflows/requests/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: bad limit=''",
   "path": "/api/v1/enterprise-workflows/requests/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_approval_requests: second page of one",
   "path": "/api/v1/enterprise-workflows/requests/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: behind the last page",
   "path": "/api/v1/enterprise-workflows/requests/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_approval_requests: an unknown parameter",
   "path": "/api/v1/enterprise-workflows/requests/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_approval_request: row 0",
   "path": "/api/v1/enterprise-workflows/requests/a10e05df-9c6f-5cd5-be99-2f0d9c77b480",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_approval_request: row 1",
   "path": "/api/v1/enterprise-workflows/requests/e9d9424b-1348-54cb-9ef1-3e37d185d79a",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_approval_request: row 2",
   "path": "/api/v1/enterprise-workflows/requests/310bd44a-d817-5030-aca3-05b0f85b6092",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_approval_request: row 3",
   "path": "/api/v1/enterprise-workflows/requests/46e15dd6-2002-5c27-b8bf-fcdb133dbb47",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_approval_request: row 4",
   "path": "/api/v1/enterprise-workflows/requests/046d680c-ff3e-50c3-9f72-e85f474713be",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_approval_request: an unknown id",
   "path": "/api/v1/enterprise-workflows/requests/00731aa4-d53f-56c3-8358-5482a4471a4c",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_approval_request: no id",
   "path": "/api/v1/enterprise-workflows/requests/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_approval_request: an unknown parameter",
   "path": "/api/v1/enterprise-workflows/requests/a10e05df-9c6f-5cd5-be99-2f0d9c77b480?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_workflow: row 0",
   "path": "/api/v1/enterprise-workflows/999f9b8e-3f49-5e43-849e-c6cdec3bb77e",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_workflow: row 1",
   "path": "/api/v1/enterprise-workflows/66112f97-92be-544b-a6d8-67061a1c3f44",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_workflow: row 2",
   "path": "/api/v1/enterprise-workflows/ab1fe862-3e5e-51a5-9333-15bfd69f81dd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_workflow: row 3",
   "path": "/api/v1/enterprise-workflows/72139d26-5646-5dd4-aa48-edbb26717eb7",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_workflow: row 4",
   "path": "/api/v1/enterprise-workflows/ce41dbaa-e30d-5be1-86b9-253e55136cd9",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_workflow: a row of a foreign project",
   "path": "/api/v1/enterprise-workflows/9afdbf14-0266-5451-89de-be0989fc48a8",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_workflow: an unknown id",
   "path": "/api/v1/enterprise-workflows/9edcb537-6497-5a1f-9ec6-4eb50a3b0da7",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_workflow: no id",
   "path": "/api/v1/enterprise-workflows/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_workflow: an unknown parameter",
   "path": "/api/v1/enterprise-workflows/999f9b8e-3f49-5e43-849e-c6cdec3bb77e?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
