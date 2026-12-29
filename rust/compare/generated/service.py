"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_service_checklist": [
   {
    "name": "0ü name shared",
    "description": "",
    "asset_type": "0ü asset_type shared",
    "items": "[]",
    "is_active": true,
    "metadata": "{}",
    "id": "36993998-26a4-5370-96ff-6e3babfd2c5f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "name": "1ü name shared",
    "description": "",
    "asset_type": null,
    "items": "[]",
    "is_active": false,
    "metadata": "{}",
    "id": "a06be72a-1849-5824-8c63-323a3ad0840c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "name": "2ü name shared",
    "description": "",
    "asset_type": "",
    "items": "[]",
    "is_active": true,
    "metadata": "{}",
    "id": "d4011d73-2d57-5e5b-a54f-cfef90324af9",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "name": "3ü name shared",
    "description": "3ü description shared",
    "asset_type": "3ü asset_type shared",
    "items": "[]",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "dd5c8977-e6cd-5423-bd32-984c3a6acf64",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "name": "4ü name shared",
    "description": "4ü description shared",
    "asset_type": "4ü asset_type shared",
    "items": "[]",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "d4adc27f-45f9-56f8-be19-eb3372e019a5",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_service_recurring_schedule": [
   {
    "project_id": "{shared}",
    "contract_id": "b1e2b7aa-00c2-5327-95a1-cb0fe28d380a",
    "name": "0ü name shared",
    "rrule": "0ü rrule shared",
    "template_ticket_data": "{}",
    "next_run_at": "0ü next_run_at shared",
    "last_run_at": "0ü last_run_at shared",
    "enabled": true,
    "metadata": "{}",
    "id": "bee84f02-cdfc-5b37-9117-9771b865a273",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": null,
    "contract_id": null,
    "name": "1ü name shared",
    "rrule": "1ü rrule shared",
    "template_ticket_data": "{}",
    "next_run_at": null,
    "last_run_at": null,
    "enabled": false,
    "metadata": "{}",
    "id": "5836e96a-bfbb-5459-bf50-8d7e1fc2937f",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "contract_id": "d0ea1db2-3e46-50bc-ab45-a401063146c9",
    "name": "2ü name shared",
    "rrule": "2ü rrule shared",
    "template_ticket_data": "{}",
    "next_run_at": "",
    "last_run_at": "",
    "enabled": true,
    "metadata": "{}",
    "id": "2e40c8eb-8fc7-5743-985d-2996d3a49404",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "contract_id": "09e6b4d4-cd0c-5099-a63d-8ec908618317",
    "name": "3ü name shared",
    "rrule": "3ü rrule shared",
    "template_ticket_data": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "next_run_at": "3ü next_run_at shared",
    "last_run_at": "3ü last_run_at shared",
    "enabled": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "50db608f-776a-5866-8d77-28353e09fe5a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "contract_id": "1fa02d39-f2c4-5108-8073-cea8bbbedc28",
    "name": "4ü name shared",
    "rrule": "4ü rrule shared",
    "template_ticket_data": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "next_run_at": "4ü next_run_at shared",
    "last_run_at": "4ü last_run_at shared",
    "enabled": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "fd9d2599-b505-5fc1-bfde-5d9329e42ba0",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_service_sla_definition": [
   {
    "name": "0ü name shared",
    "description": "",
    "response_time_minutes": 7,
    "resolution_time_minutes": 7,
    "severity_levels": "{}",
    "is_active": true,
    "metadata": "{}",
    "id": "a5f1b553-3a0c-5f25-ba80-01f2e7a691b1",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "name": "1ü name shared",
    "description": "",
    "response_time_minutes": 0,
    "resolution_time_minutes": 0,
    "severity_levels": "{}",
    "is_active": false,
    "metadata": "{}",
    "id": "1f3f8351-b25c-508e-9d9d-5a323496a320",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "name": "2ü name shared",
    "description": "",
    "response_time_minutes": 0,
    "resolution_time_minutes": 0,
    "severity_levels": "{}",
    "is_active": true,
    "metadata": "{}",
    "id": "217230d1-d66d-50ab-97ed-d0f8b1d41bfb",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "name": "3ü name shared",
    "description": "3ü description shared",
    "response_time_minutes": 2147483647,
    "resolution_time_minutes": 2147483647,
    "severity_levels": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "is_active": false,
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "52e21533-88ac-5fc2-9d79-3384958486dd",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "name": "4ü name shared",
    "description": "4ü description shared",
    "response_time_minutes": -3,
    "resolution_time_minutes": -3,
    "severity_levels": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "is_active": true,
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "ac90b914-d999-508e-b720-707138c79d78",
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
   "name": "list_checklists: all rows",
   "path": "/api/v1/service/checklists/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: asset_type = '0ü asset_type shared'",
   "path": "/api/v1/service/checklists/?asset_type=0%C3%BC%20asset_type%20shared",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: asset_type = 'ü'",
   "path": "/api/v1/service/checklists/?asset_type=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: asset_type = 'no such text'",
   "path": "/api/v1/service/checklists/?asset_type=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: asset_type = '%'",
   "path": "/api/v1/service/checklists/?asset_type=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: asset_type = ''",
   "path": "/api/v1/service/checklists/?asset_type=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: active_only on",
   "path": "/api/v1/service/checklists/?active_only=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: active_only off",
   "path": "/api/v1/service/checklists/?active_only=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: bad active_only='nothing'",
   "path": "/api/v1/service/checklists/?active_only=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad active_only=''",
   "path": "/api/v1/service/checklists/?active_only=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: offset = 0",
   "path": "/api/v1/service/checklists/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: offset = 2",
   "path": "/api/v1/service/checklists/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: offset = 1000",
   "path": "/api/v1/service/checklists/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: bad offset='-1'",
   "path": "/api/v1/service/checklists/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad offset='x'",
   "path": "/api/v1/service/checklists/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad offset='1.5'",
   "path": "/api/v1/service/checklists/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad offset=''",
   "path": "/api/v1/service/checklists/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: limit = 1",
   "path": "/api/v1/service/checklists/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: limit = 2",
   "path": "/api/v1/service/checklists/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: limit = 500",
   "path": "/api/v1/service/checklists/?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: bad limit='0'",
   "path": "/api/v1/service/checklists/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad limit='501'",
   "path": "/api/v1/service/checklists/?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad limit='x'",
   "path": "/api/v1/service/checklists/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad limit='1.5'",
   "path": "/api/v1/service/checklists/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: bad limit=''",
   "path": "/api/v1/service/checklists/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_checklists: second page of one",
   "path": "/api/v1/service/checklists/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: behind the last page",
   "path": "/api/v1/service/checklists/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_checklists: an unknown parameter",
   "path": "/api/v1/service/checklists/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_checklist: row 0",
   "path": "/api/v1/service/checklists/36993998-26a4-5370-96ff-6e3babfd2c5f",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_checklist: row 1",
   "path": "/api/v1/service/checklists/a06be72a-1849-5824-8c63-323a3ad0840c",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_checklist: row 2",
   "path": "/api/v1/service/checklists/d4011d73-2d57-5e5b-a54f-cfef90324af9",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_checklist: row 3",
   "path": "/api/v1/service/checklists/dd5c8977-e6cd-5423-bd32-984c3a6acf64",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_checklist: row 4",
   "path": "/api/v1/service/checklists/d4adc27f-45f9-56f8-be19-eb3372e019a5",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_checklist: an unknown id",
   "path": "/api/v1/service/checklists/afc36a47-ea1b-5d73-a764-45c1757eca35",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_checklist: no id",
   "path": "/api/v1/service/checklists/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_checklist: an unknown parameter",
   "path": "/api/v1/service/checklists/36993998-26a4-5370-96ff-6e3babfd2c5f?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_recurring_schedule: row 0",
   "path": "/api/v1/service/recurring-schedules/bee84f02-cdfc-5b37-9117-9771b865a273",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_recurring_schedule: row 1",
   "path": "/api/v1/service/recurring-schedules/5836e96a-bfbb-5459-bf50-8d7e1fc2937f",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_recurring_schedule: row 2",
   "path": "/api/v1/service/recurring-schedules/2e40c8eb-8fc7-5743-985d-2996d3a49404",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_recurring_schedule: row 3",
   "path": "/api/v1/service/recurring-schedules/50db608f-776a-5866-8d77-28353e09fe5a",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_recurring_schedule: row 4",
   "path": "/api/v1/service/recurring-schedules/fd9d2599-b505-5fc1-bfde-5d9329e42ba0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_recurring_schedule: a row of a foreign project",
   "path": "/api/v1/service/recurring-schedules/e0ab26a6-51e3-58a6-a5d7-22990c1a7152",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_recurring_schedule: an unknown id",
   "path": "/api/v1/service/recurring-schedules/3962ad9a-dc34-5688-8a12-a46d4b4cd770",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_recurring_schedule: no id",
   "path": "/api/v1/service/recurring-schedules/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_recurring_schedule: an unknown parameter",
   "path": "/api/v1/service/recurring-schedules/bee84f02-cdfc-5b37-9117-9771b865a273?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: all rows",
   "path": "/api/v1/service/sla-definitions/",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: active_only on",
   "path": "/api/v1/service/sla-definitions/?active_only=true",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: active_only off",
   "path": "/api/v1/service/sla-definitions/?active_only=false",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: bad active_only='nothing'",
   "path": "/api/v1/service/sla-definitions/?active_only=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad active_only=''",
   "path": "/api/v1/service/sla-definitions/?active_only=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: offset = 0",
   "path": "/api/v1/service/sla-definitions/?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: offset = 2",
   "path": "/api/v1/service/sla-definitions/?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: offset = 1000",
   "path": "/api/v1/service/sla-definitions/?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: bad offset='-1'",
   "path": "/api/v1/service/sla-definitions/?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad offset='x'",
   "path": "/api/v1/service/sla-definitions/?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad offset='1.5'",
   "path": "/api/v1/service/sla-definitions/?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad offset=''",
   "path": "/api/v1/service/sla-definitions/?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: limit = 1",
   "path": "/api/v1/service/sla-definitions/?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: limit = 2",
   "path": "/api/v1/service/sla-definitions/?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: limit = 500",
   "path": "/api/v1/service/sla-definitions/?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: bad limit='0'",
   "path": "/api/v1/service/sla-definitions/?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad limit='501'",
   "path": "/api/v1/service/sla-definitions/?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad limit='x'",
   "path": "/api/v1/service/sla-definitions/?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad limit='1.5'",
   "path": "/api/v1/service/sla-definitions/?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: bad limit=''",
   "path": "/api/v1/service/sla-definitions/?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_slas: second page of one",
   "path": "/api/v1/service/sla-definitions/?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: behind the last page",
   "path": "/api/v1/service/sla-definitions/?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_slas: an unknown parameter",
   "path": "/api/v1/service/sla-definitions/?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_sla: row 0",
   "path": "/api/v1/service/sla-definitions/a5f1b553-3a0c-5f25-ba80-01f2e7a691b1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_sla: row 1",
   "path": "/api/v1/service/sla-definitions/1f3f8351-b25c-508e-9d9d-5a323496a320",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_sla: row 2",
   "path": "/api/v1/service/sla-definitions/217230d1-d66d-50ab-97ed-d0f8b1d41bfb",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_sla: row 3",
   "path": "/api/v1/service/sla-definitions/52e21533-88ac-5fc2-9d79-3384958486dd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_sla: row 4",
   "path": "/api/v1/service/sla-definitions/ac90b914-d999-508e-b720-707138c79d78",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_sla: an unknown id",
   "path": "/api/v1/service/sla-definitions/89de069d-7bc0-578c-a5cf-6c9069c0c50c",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_sla: no id",
   "path": "/api/v1/service/sla-definitions/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_sla: an unknown parameter",
   "path": "/api/v1/service/sla-definitions/a5f1b553-3a0c-5f25-ba80-01f2e7a691b1?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
