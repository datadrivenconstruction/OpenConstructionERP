"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_schedule_schedule": [
   {
    "project_id": "{shared}",
    "name": "0ü name shared",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-01",
    "end_date": "2026-12-01",
    "status": "draft",
    "data_date": "2026-12-01",
    "created_by": "b272ed36-c822-597e-ad80-e9887b1f7d9f",
    "metadata": "{}",
    "id": "bd6830ef-28e6-5c40-ab4c-223d6cb70b00",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "1ü name shared",
    "schedule_type": "master",
    "description": "",
    "start_date": null,
    "end_date": null,
    "status": "draft",
    "data_date": null,
    "created_by": null,
    "metadata": "{}",
    "id": "86e0a11c-d10c-5171-917c-04265f21d330",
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
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-03",
    "end_date": "2026-12-03",
    "status": "draft",
    "data_date": "2026-12-03",
    "created_by": "0af8566f-a0a1-5780-9137-363def410f53",
    "metadata": "{}",
    "id": "3234038a-2f9d-5381-b861-1bef307e4d33",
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
    "schedule_type": "3ü schedule_type shared",
    "description": "3ü description shared",
    "start_date": "2026-12-04",
    "end_date": "2026-12-04",
    "status": "3ü status shared",
    "data_date": "2026-12-04",
    "created_by": "79067257-c85b-5506-b121-07a4d6c6fd9d",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "3760606e-4a50-57bf-a858-3d48b456dc0d",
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
    "schedule_type": "4ü schedule_type shared",
    "description": "4ü description shared",
    "start_date": "2026-12-05",
    "end_date": "2026-12-05",
    "status": "4ü status shared",
    "data_date": "2026-12-05",
    "created_by": "a533b144-1ca7-5dce-a522-301e1568e254",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "b04a7918-12da-559d-be38-cb08dd0caaa4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "0ü name own",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-01",
    "end_date": "2026-12-01",
    "status": "draft",
    "data_date": "2026-12-01",
    "created_by": "98db62c1-a2f7-50f9-a7ff-4bd960b19e46",
    "metadata": "{}",
    "id": "579ccc75-d379-50d9-b79a-659875e0f202",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "1ü name own",
    "schedule_type": "master",
    "description": "",
    "start_date": null,
    "end_date": null,
    "status": "draft",
    "data_date": null,
    "created_by": null,
    "metadata": "{}",
    "id": "49b7e181-676b-5282-b2b5-e451287aa3b8",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "2ü name own",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-03",
    "end_date": "2026-12-03",
    "status": "draft",
    "data_date": "2026-12-03",
    "created_by": "2921b952-4080-5e99-be72-6e793d8722b6",
    "metadata": "{}",
    "id": "21638e84-bcd3-5b40-bb4d-2969561534c0",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "3ü name own",
    "schedule_type": "3ü schedule_type own",
    "description": "3ü description own",
    "start_date": "2026-12-04",
    "end_date": "2026-12-04",
    "status": "3ü status own",
    "data_date": "2026-12-04",
    "created_by": "cb7b071d-9348-5c51-8a53-cdeaa72c779c",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "4cb86e58-ff75-5ea8-b881-c375b2015110",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "4ü name own",
    "schedule_type": "4ü schedule_type own",
    "description": "4ü description own",
    "start_date": "2026-12-05",
    "end_date": "2026-12-05",
    "status": "4ü status own",
    "data_date": "2026-12-05",
    "created_by": "d7339cbe-aa6f-537d-8157-1adaa583c967",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "00a09549-cfec-5a0d-a77c-b8524a9357e4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "0ü name foreign",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-01",
    "end_date": "2026-12-01",
    "status": "draft",
    "data_date": "2026-12-01",
    "created_by": "cefb8956-ac8c-54f7-88e8-bfe688a965cb",
    "metadata": "{}",
    "id": "2c85354d-b043-5885-b70f-d92bf30e0e07",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "1ü name foreign",
    "schedule_type": "master",
    "description": "",
    "start_date": null,
    "end_date": null,
    "status": "draft",
    "data_date": null,
    "created_by": null,
    "metadata": "{}",
    "id": "e3189369-dfd9-5fab-82f1-5991ebb49927",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "2ü name foreign",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-03",
    "end_date": "2026-12-03",
    "status": "draft",
    "data_date": "2026-12-03",
    "created_by": "2561ca71-8d4c-5f44-b686-34c790c546e7",
    "metadata": "{}",
    "id": "2bab62b0-48f4-59b4-9915-878c87d921c0",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "3ü name foreign",
    "schedule_type": "3ü schedule_type foreign",
    "description": "3ü description foreign",
    "start_date": "2026-12-04",
    "end_date": "2026-12-04",
    "status": "3ü status foreign",
    "data_date": "2026-12-04",
    "created_by": "bef75e37-e9f2-538d-9769-50451ade7e98",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "96e3773f-fc1f-5f9e-8a59-08a6d0941bc7",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "4ü name foreign",
    "schedule_type": "4ü schedule_type foreign",
    "description": "4ü description foreign",
    "start_date": "2026-12-05",
    "end_date": "2026-12-05",
    "status": "4ü status foreign",
    "data_date": "2026-12-05",
    "created_by": "2fe940b7-2882-5cfc-a08f-aa0e2f4bf978",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "f715d078-b92d-5c95-a201-c2b13e283837",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "0ü name archived",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-01",
    "end_date": "2026-12-01",
    "status": "draft",
    "data_date": "2026-12-01",
    "created_by": "d696a1c4-61d0-5b43-86f3-eb5af9c98410",
    "metadata": "{}",
    "id": "29bbbf3b-86b7-5d75-9560-5f92d471b91f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "1ü name archived",
    "schedule_type": "master",
    "description": "",
    "start_date": null,
    "end_date": null,
    "status": "draft",
    "data_date": null,
    "created_by": null,
    "metadata": "{}",
    "id": "cccedfb0-ac8e-51ed-9be9-6ec2a2dd2e4c",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "2ü name archived",
    "schedule_type": "master",
    "description": "",
    "start_date": "2026-12-03",
    "end_date": "2026-12-03",
    "status": "draft",
    "data_date": "2026-12-03",
    "created_by": "a0fe96a6-1207-5a38-99aa-5ad6ff5d381e",
    "metadata": "{}",
    "id": "574e5913-84d3-55d3-9de7-63c62207e56a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "3ü name archived",
    "schedule_type": "3ü schedule_type archived",
    "description": "3ü description archived",
    "start_date": "2026-12-04",
    "end_date": "2026-12-04",
    "status": "3ü status archived",
    "data_date": "2026-12-04",
    "created_by": "4dbfc2e5-defe-531d-a1e9-09c70e752494",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "1cba4ed1-c169-5633-826e-13242e40e73c",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "4ü name archived",
    "schedule_type": "4ü schedule_type archived",
    "description": "4ü description archived",
    "start_date": "2026-12-05",
    "end_date": "2026-12-05",
    "status": "4ü status archived",
    "data_date": "2026-12-05",
    "created_by": "ffe17142-b2fb-539d-8f7e-85ebc6e98fd5",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "3a7d850c-735e-5801-aac8-82613df474ff",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_baseline": [
   {
    "schedule_id": "1f5bd362-4463-5d23-b485-fab72bd8717f",
    "project_id": "{shared}",
    "name": "0ü name shared",
    "baseline_date": "2026-12-01",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "b272ed36-c822-597e-ad80-e9887b1f7d9f",
    "metadata": "{}",
    "id": "055046d4-8775-5e92-ba9a-13d228d79f28",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "schedule_id": null,
    "project_id": "{shared}",
    "name": "1ü name shared",
    "baseline_date": "2026-12-02",
    "snapshot_data": "{}",
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "44e4b8ee-da31-5c1f-be72-d4afc6ea5633",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "schedule_id": "a693ace8-819d-5513-b33d-287c6b50e7d8",
    "project_id": "{shared}",
    "name": "2ü name shared",
    "baseline_date": "2026-12-03",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "0af8566f-a0a1-5780-9137-363def410f53",
    "metadata": "{}",
    "id": "6ccbd867-4acc-5030-bcd4-f2453c878406",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "schedule_id": "dda769a7-3460-5300-afaf-84c13c70e527",
    "project_id": "{shared}",
    "name": "3ü name shared",
    "baseline_date": "2026-12-04",
    "snapshot_data": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "is_active": false,
    "created_by": "79067257-c85b-5506-b121-07a4d6c6fd9d",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "399b013c-3759-57b7-9eb2-7955b4c16d6f",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "schedule_id": "3dbf3ab4-4d60-5c80-b05f-470d3b043b79",
    "project_id": "{shared}",
    "name": "4ü name shared",
    "baseline_date": "2026-12-05",
    "snapshot_data": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "is_active": true,
    "created_by": "a533b144-1ca7-5dce-a522-301e1568e254",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "5fbf7865-c99d-5759-97ef-c5f379e8e573",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "schedule_id": "7c7a6ed0-675a-55b8-b0ad-89081fa05398",
    "project_id": "{own}",
    "name": "0ü name own",
    "baseline_date": "2026-12-01",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "98db62c1-a2f7-50f9-a7ff-4bd960b19e46",
    "metadata": "{}",
    "id": "9bcf0817-e4ad-5e87-ad76-5cb4d56ef26d",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "schedule_id": null,
    "project_id": "{own}",
    "name": "1ü name own",
    "baseline_date": "2026-12-02",
    "snapshot_data": "{}",
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "9418f122-813f-5465-8706-d7a0ae8f805b",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "schedule_id": "f88c2609-a868-5fa8-93f2-1ccd6b5f93d4",
    "project_id": "{own}",
    "name": "2ü name own",
    "baseline_date": "2026-12-03",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "2921b952-4080-5e99-be72-6e793d8722b6",
    "metadata": "{}",
    "id": "40774c7d-043e-5e81-ad8e-620ae78e4ba7",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "schedule_id": "f0f7ec49-63e0-5b36-94af-f90520f7b23f",
    "project_id": "{own}",
    "name": "3ü name own",
    "baseline_date": "2026-12-04",
    "snapshot_data": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "is_active": false,
    "created_by": "cb7b071d-9348-5c51-8a53-cdeaa72c779c",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "e19641b1-f577-5748-b791-12ee34eac5f2",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "schedule_id": "894de30b-a3cf-5753-91ba-42136d917b94",
    "project_id": "{own}",
    "name": "4ü name own",
    "baseline_date": "2026-12-05",
    "snapshot_data": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "is_active": true,
    "created_by": "d7339cbe-aa6f-537d-8157-1adaa583c967",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "ffff4c9f-37c5-533d-993b-5c90baf787f5",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "schedule_id": "5d5a6037-24b9-548d-8f8b-8cf21521ee5a",
    "project_id": "{foreign}",
    "name": "0ü name foreign",
    "baseline_date": "2026-12-01",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "cefb8956-ac8c-54f7-88e8-bfe688a965cb",
    "metadata": "{}",
    "id": "d23908e3-82e2-5391-997f-dd392309c3c6",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "schedule_id": null,
    "project_id": "{foreign}",
    "name": "1ü name foreign",
    "baseline_date": "2026-12-02",
    "snapshot_data": "{}",
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "231e66e8-1705-5fd5-9ce5-ae4a6c2564c5",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "schedule_id": "e962eaf3-7cf7-5d0c-8f5c-c66961ddf768",
    "project_id": "{foreign}",
    "name": "2ü name foreign",
    "baseline_date": "2026-12-03",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "2561ca71-8d4c-5f44-b686-34c790c546e7",
    "metadata": "{}",
    "id": "26b346b9-24ab-58cc-8953-1bb8c9cc0616",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "schedule_id": "843f4bb4-e105-5f41-85b0-7694a6e7069a",
    "project_id": "{foreign}",
    "name": "3ü name foreign",
    "baseline_date": "2026-12-04",
    "snapshot_data": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "is_active": false,
    "created_by": "bef75e37-e9f2-538d-9769-50451ade7e98",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "1e706747-f3d5-55fd-8620-b7a42ae1e36a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "schedule_id": "a1719325-bab6-5fdc-9a74-d675eb342e0b",
    "project_id": "{foreign}",
    "name": "4ü name foreign",
    "baseline_date": "2026-12-05",
    "snapshot_data": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "is_active": true,
    "created_by": "2fe940b7-2882-5cfc-a08f-aa0e2f4bf978",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "5065cbff-9524-565f-a38b-a1f2e3cd0555",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "schedule_id": "2fc02df0-daa9-5028-aa0b-90a022fa76ee",
    "project_id": "{archived}",
    "name": "0ü name archived",
    "baseline_date": "2026-12-01",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "d696a1c4-61d0-5b43-86f3-eb5af9c98410",
    "metadata": "{}",
    "id": "2c77835e-02e8-5e7e-b6d6-d0c8e76a4f55",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "schedule_id": null,
    "project_id": "{archived}",
    "name": "1ü name archived",
    "baseline_date": "2026-12-02",
    "snapshot_data": "{}",
    "is_active": false,
    "created_by": null,
    "metadata": "{}",
    "id": "934f952f-2e3a-5e75-bf1c-a9ac16776415",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "schedule_id": "a00c50da-18ea-5399-af71-c6cc76b7abb6",
    "project_id": "{archived}",
    "name": "2ü name archived",
    "baseline_date": "2026-12-03",
    "snapshot_data": "{}",
    "is_active": true,
    "created_by": "a0fe96a6-1207-5a38-99aa-5ad6ff5d381e",
    "metadata": "{}",
    "id": "3225bfdc-0f9d-54d1-9afd-0fc132b50143",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "schedule_id": "17b62531-f492-5b37-ad47-a0de95184479",
    "project_id": "{archived}",
    "name": "3ü name archived",
    "baseline_date": "2026-12-04",
    "snapshot_data": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "is_active": false,
    "created_by": "4dbfc2e5-defe-531d-a1e9-09c70e752494",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "3bd36bb5-663b-5dd5-827d-31243c145572",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "schedule_id": "c68819b2-aaf7-5004-9444-a53cf36838ca",
    "project_id": "{archived}",
    "name": "4ü name archived",
    "baseline_date": "2026-12-05",
    "snapshot_data": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "is_active": true,
    "created_by": "ffe17142-b2fb-539d-8f7e-85ebc6e98fd5",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "6b20cc46-8b0c-568f-84c0-d2910a9042a7",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_schedule_progress": [
   {
    "project_id": "{shared}",
    "activity_id": "291fdba6-e4f1-53eb-bdf9-ad874a7d0f30",
    "update_date": "2026-12-01",
    "progress_pct": "0ü progres",
    "actual_start": "0ü actual_start shar",
    "actual_finish": "0ü actual_finish sha",
    "remaining_duration": "0ü remaini",
    "notes": "0ü notes shared",
    "status": "draft",
    "submitted_by": "6e6f0e05-28ea-5ade-a823-de872bc37d8c",
    "approved_by": "a90bd3dd-79d0-537d-a8a6-4da9ceedb0aa",
    "metadata": "{}",
    "id": "82254705-18a5-5ace-9cdc-66bfdef5868b",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "activity_id": null,
    "update_date": "2026-12-02",
    "progress_pct": null,
    "actual_start": null,
    "actual_finish": null,
    "remaining_duration": null,
    "notes": null,
    "status": "draft",
    "submitted_by": null,
    "approved_by": null,
    "metadata": "{}",
    "id": "12d9cc97-4d07-5b77-86f2-421e88ed07b2",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "activity_id": "7aa07bce-5770-5d67-bf94-bb4f3652c4cd",
    "update_date": "2026-12-03",
    "progress_pct": "",
    "actual_start": "",
    "actual_finish": "",
    "remaining_duration": "",
    "notes": "",
    "status": "draft",
    "submitted_by": "4fca30c9-26bd-5a07-a360-e28efcd0f95d",
    "approved_by": "db08ea9b-895e-57ea-8f57-27cbfedf08c1",
    "metadata": "{}",
    "id": "c7be3c9f-3ccd-5759-b61b-a58b109bba1d",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "activity_id": "09f1669a-8fe2-5e83-89b1-c142266986dc",
    "update_date": "2026-12-04",
    "progress_pct": "3ü progres",
    "actual_start": "3ü actual_start shar",
    "actual_finish": "3ü actual_finish sha",
    "remaining_duration": "3ü remaini",
    "notes": "3ü notes shared",
    "status": "3ü status shared",
    "submitted_by": "5ac6bc75-c0ea-533d-a584-c2028063f907",
    "approved_by": "6fa94b8f-b9f8-50d9-bd44-f12ff4ca03df",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "1c0f8b4c-d6d3-5fd7-bb96-009cbe7eaa53",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "activity_id": "f072153f-2ef6-57e1-9911-84dd1d21f1d5",
    "update_date": "2026-12-05",
    "progress_pct": "4ü progres",
    "actual_start": "4ü actual_start shar",
    "actual_finish": "4ü actual_finish sha",
    "remaining_duration": "4ü remaini",
    "notes": "4ü notes shared",
    "status": "4ü status shared",
    "submitted_by": "637c894f-b2ee-52cd-aa03-91cff51dfc86",
    "approved_by": "59e325d4-76d3-5601-95b3-72bf7bb73cdc",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "c4368ee6-65c5-5cf5-89ae-e9a46367798e",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "activity_id": "3f7dd870-7a01-535e-8a42-ca1a235f4d97",
    "update_date": "2026-12-01",
    "progress_pct": "0ü progres",
    "actual_start": "0ü actual_start own",
    "actual_finish": "0ü actual_finish own",
    "remaining_duration": "0ü remaini",
    "notes": "0ü notes own",
    "status": "draft",
    "submitted_by": "e17002e0-75ad-55e0-9854-6c9934abc812",
    "approved_by": "197714b7-9d3a-5531-a7d8-c1a2e271a5d4",
    "metadata": "{}",
    "id": "21a757f8-8695-5b3e-afb2-eafd3cc65077",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "activity_id": null,
    "update_date": "2026-12-02",
    "progress_pct": null,
    "actual_start": null,
    "actual_finish": null,
    "remaining_duration": null,
    "notes": null,
    "status": "draft",
    "submitted_by": null,
    "approved_by": null,
    "metadata": "{}",
    "id": "8b5034ff-1a47-5272-8184-eb9202597245",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "activity_id": "bdc3a967-1dfc-543c-9805-297e81e9770b",
    "update_date": "2026-12-03",
    "progress_pct": "",
    "actual_start": "",
    "actual_finish": "",
    "remaining_duration": "",
    "notes": "",
    "status": "draft",
    "submitted_by": "fbea2241-a0e3-5532-93aa-ab5aa5756796",
    "approved_by": "04516daf-43e8-56cf-a300-d0a3db727023",
    "metadata": "{}",
    "id": "94237f2e-145e-5f39-ad59-958cd4b615d1",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "activity_id": "73bfd18d-1cc7-59ab-beba-e7de5e3eb4ec",
    "update_date": "2026-12-04",
    "progress_pct": "3ü progres",
    "actual_start": "3ü actual_start own",
    "actual_finish": "3ü actual_finish own",
    "remaining_duration": "3ü remaini",
    "notes": "3ü notes own",
    "status": "3ü status own",
    "submitted_by": "e877a734-fc5b-5a52-a494-c66fabb71fd2",
    "approved_by": "5ec58a16-8762-5e28-8324-503762f9f271",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "79b7ff7c-3388-5e01-94ef-4d982c4b9609",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{own}",
    "activity_id": "d2db81f5-77f4-52d3-9f5a-5c176c7e921b",
    "update_date": "2026-12-05",
    "progress_pct": "4ü progres",
    "actual_start": "4ü actual_start own",
    "actual_finish": "4ü actual_finish own",
    "remaining_duration": "4ü remaini",
    "notes": "4ü notes own",
    "status": "4ü status own",
    "submitted_by": "699a0513-b4c8-516c-95ab-2a591289d1d8",
    "approved_by": "cde957d5-4da6-57d8-abe5-ca06997630a7",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "247bf692-ce41-5e29-bb61-f2c5031f0fa1",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "activity_id": "b0e26f48-5ea4-550e-bd9b-dbb9c540ad7a",
    "update_date": "2026-12-01",
    "progress_pct": "0ü progres",
    "actual_start": "0ü actual_start fore",
    "actual_finish": "0ü actual_finish for",
    "remaining_duration": "0ü remaini",
    "notes": "0ü notes foreign",
    "status": "draft",
    "submitted_by": "b958d70a-8a04-5bd4-bbab-4fba7c1f320f",
    "approved_by": "9dfed339-6492-5dbc-b687-3ff79a9b9359",
    "metadata": "{}",
    "id": "80ac63b0-2f73-5ea7-9401-25da60e07e61",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "activity_id": null,
    "update_date": "2026-12-02",
    "progress_pct": null,
    "actual_start": null,
    "actual_finish": null,
    "remaining_duration": null,
    "notes": null,
    "status": "draft",
    "submitted_by": null,
    "approved_by": null,
    "metadata": "{}",
    "id": "6147c671-bb22-51bb-b2ff-7cca3b02688a",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "activity_id": "6774cd39-0c6b-562e-9301-c0535a1bbd73",
    "update_date": "2026-12-03",
    "progress_pct": "",
    "actual_start": "",
    "actual_finish": "",
    "remaining_duration": "",
    "notes": "",
    "status": "draft",
    "submitted_by": "d5bc41ca-efde-5ae9-ac01-9e22e131acd2",
    "approved_by": "170442ae-13c7-54d9-9a3d-93342c8ac249",
    "metadata": "{}",
    "id": "eeba1356-4b58-5fd6-9c72-0cfea869ec9c",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "activity_id": "3dea87bb-8d1a-5b2a-a256-fe6162392e1d",
    "update_date": "2026-12-04",
    "progress_pct": "3ü progres",
    "actual_start": "3ü actual_start fore",
    "actual_finish": "3ü actual_finish for",
    "remaining_duration": "3ü remaini",
    "notes": "3ü notes foreign",
    "status": "3ü status foreign",
    "submitted_by": "9a155421-a2d0-58da-85b1-73e6323d6769",
    "approved_by": "d4bb27cb-4e92-56ea-a7ac-91e4c11c76a4",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "e845e7bf-f04c-5596-97b4-4305784b5a24",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "activity_id": "7e86134a-9deb-5214-a532-cf10f76c4dad",
    "update_date": "2026-12-05",
    "progress_pct": "4ü progres",
    "actual_start": "4ü actual_start fore",
    "actual_finish": "4ü actual_finish for",
    "remaining_duration": "4ü remaini",
    "notes": "4ü notes foreign",
    "status": "4ü status foreign",
    "submitted_by": "ddc54d72-6bb8-5b88-b77a-07eb14314f80",
    "approved_by": "5a880bd9-28e9-54c9-93e5-2eb8838bd5ed",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "16a7b156-82c9-52ff-b5e9-84a10eb374c2",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "activity_id": "e0f2a5f2-1edc-5594-8c3d-48a5f3076639",
    "update_date": "2026-12-01",
    "progress_pct": "0ü progres",
    "actual_start": "0ü actual_start arch",
    "actual_finish": "0ü actual_finish arc",
    "remaining_duration": "0ü remaini",
    "notes": "0ü notes archived",
    "status": "draft",
    "submitted_by": "e378572a-1dc2-5c3b-b6b8-8b0857962841",
    "approved_by": "1ad3a52b-aa8f-555b-bee5-c24a3e76ead4",
    "metadata": "{}",
    "id": "bc7767d2-04f4-58ab-b5bd-edd6318ad291",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "activity_id": null,
    "update_date": "2026-12-02",
    "progress_pct": null,
    "actual_start": null,
    "actual_finish": null,
    "remaining_duration": null,
    "notes": null,
    "status": "draft",
    "submitted_by": null,
    "approved_by": null,
    "metadata": "{}",
    "id": "3c3b84b1-1f7a-5a97-ad1d-840684822a73",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "activity_id": "7a7e66e5-7902-58e7-8063-c04b8469638c",
    "update_date": "2026-12-03",
    "progress_pct": "",
    "actual_start": "",
    "actual_finish": "",
    "remaining_duration": "",
    "notes": "",
    "status": "draft",
    "submitted_by": "93574091-7ce0-5525-bdf3-a8e366d06d96",
    "approved_by": "f027fb24-78e3-5483-a105-85287463900e",
    "metadata": "{}",
    "id": "fdadd40d-8ded-50db-ad9c-e5012b43646e",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "activity_id": "365f0974-bd36-580a-a454-bf5736d7aec1",
    "update_date": "2026-12-04",
    "progress_pct": "3ü progres",
    "actual_start": "3ü actual_start arch",
    "actual_finish": "3ü actual_finish arc",
    "remaining_duration": "3ü remaini",
    "notes": "3ü notes archived",
    "status": "3ü status archived",
    "submitted_by": "69755d92-70f6-52d3-ad56-274d596c9ffc",
    "approved_by": "4c28db9c-8219-5f15-b736-c9f00ca7927c",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "9fbf93c8-602a-5c7e-b57e-b9347012712f",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "activity_id": "453c57de-eb0f-5d7c-90e1-181950cb06df",
    "update_date": "2026-12-05",
    "progress_pct": "4ü progres",
    "actual_start": "4ü actual_start arch",
    "actual_finish": "4ü actual_finish arc",
    "remaining_duration": "4ü remaini",
    "notes": "4ü notes archived",
    "status": "4ü status archived",
    "submitted_by": "f786ab12-ea7f-5015-97d0-adbc4df2ae4d",
    "approved_by": "e64bcc48-2395-53b8-9cc3-632387d7301b",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "ed69280b-a597-5d4c-b4e2-7ad41b52d955",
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
   "name": "list_schedules: all rows",
   "path": "/api/v1/schedule/schedules/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: offset = 0",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: offset = 2",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: offset = 1000",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: bad offset='-1'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad offset='x'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad offset='1.5'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad offset=''",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: limit = 1",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: limit = 2",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: limit = 100",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: bad limit='0'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad limit='101'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad limit='x'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad limit='1.5'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad limit=''",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: archive_state = current",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&archive_state=current",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: archive_state = archived",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&archive_state=archived",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: archive_state = all",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&archive_state=all",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: bad archive_state='no_such_value'",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&archive_state=no_such_value",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: bad archive_state=''",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&archive_state=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_schedules: second page of one",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: behind the last page",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_schedules: an unknown parameter",
   "path": "/api/v1/schedule/schedules/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_baselines: all rows",
   "path": "/api/v1/schedule/baselines/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_baselines: an unknown parameter",
   "path": "/api/v1/schedule/baselines/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_baseline: row 0",
   "path": "/api/v1/schedule/baselines/055046d4-8775-5e92-ba9a-13d228d79f28",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_baseline: row 1",
   "path": "/api/v1/schedule/baselines/44e4b8ee-da31-5c1f-be72-d4afc6ea5633",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_baseline: row 2",
   "path": "/api/v1/schedule/baselines/6ccbd867-4acc-5030-bcd4-f2453c878406",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_baseline: row 3",
   "path": "/api/v1/schedule/baselines/399b013c-3759-57b7-9eb2-7955b4c16d6f",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_baseline: row 4",
   "path": "/api/v1/schedule/baselines/5fbf7865-c99d-5759-97ef-c5f379e8e573",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_baseline: a row of a foreign project",
   "path": "/api/v1/schedule/baselines/9bcf0817-e4ad-5e87-ad76-5cb4d56ef26d",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_baseline: an unknown id",
   "path": "/api/v1/schedule/baselines/d5ff6218-bdd2-5537-b7a4-8d5e27b146fb",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_baseline: no id",
   "path": "/api/v1/schedule/baselines/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_baseline: an unknown parameter",
   "path": "/api/v1/schedule/baselines/055046d4-8775-5e92-ba9a-13d228d79f28?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_progress_updates: all rows",
   "path": "/api/v1/schedule/progress-updates/?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_progress_updates: activity_id of a row",
   "path": "/api/v1/schedule/progress-updates/?project_id={shared}&activity_id=291fdba6-e4f1-53eb-bdf9-ad874a7d0f30",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_progress_updates: activity_id of nothing",
   "path": "/api/v1/schedule/progress-updates/?project_id={shared}&activity_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_progress_updates: bad activity_id='nothing'",
   "path": "/api/v1/schedule/progress-updates/?project_id={shared}&activity_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_progress_updates: bad activity_id=''",
   "path": "/api/v1/schedule/progress-updates/?project_id={shared}&activity_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_progress_updates: an unknown parameter",
   "path": "/api/v1/schedule/progress-updates/?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_progress_update: row 0",
   "path": "/api/v1/schedule/progress-updates/82254705-18a5-5ace-9cdc-66bfdef5868b",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_progress_update: row 1",
   "path": "/api/v1/schedule/progress-updates/12d9cc97-4d07-5b77-86f2-421e88ed07b2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_progress_update: row 2",
   "path": "/api/v1/schedule/progress-updates/c7be3c9f-3ccd-5759-b61b-a58b109bba1d",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_progress_update: row 3",
   "path": "/api/v1/schedule/progress-updates/1c0f8b4c-d6d3-5fd7-bb96-009cbe7eaa53",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_progress_update: row 4",
   "path": "/api/v1/schedule/progress-updates/c4368ee6-65c5-5cf5-89ae-e9a46367798e",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_progress_update: a row of a foreign project",
   "path": "/api/v1/schedule/progress-updates/21a757f8-8695-5b3e-afb2-eafd3cc65077",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_progress_update: an unknown id",
   "path": "/api/v1/schedule/progress-updates/d0ef8f49-91de-53f0-aa26-51b04a5579fe",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_progress_update: no id",
   "path": "/api/v1/schedule/progress-updates/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_progress_update: an unknown parameter",
   "path": "/api/v1/schedule/progress-updates/82254705-18a5-5ace-9cdc-66bfdef5868b?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
