"""Written by rust/port.py."""

from kit import written

ROWS, CASES = written(r"""
{
 "rows": {
  "oe_carbon_inventory": [
   {
    "project_id": "{shared}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-01"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "0ü notes shared",
    "created_by": "0ü created_by shared",
    "metadata": "{}",
    "id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": null,
    "status": "draft",
    "totals": "{}",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-03"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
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
    "scope": "3ü scope shared",
    "as_of_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status shared",
    "totals": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "notes": "3ü notes shared",
    "created_by": "3ü created_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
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
    "scope": "4ü scope shared",
    "as_of_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status shared",
    "totals": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "notes": "4ü notes shared",
    "created_by": "4ü created_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "03241422-ec3e-5336-8d07-520ace38119f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-01"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "0ü notes own",
    "created_by": "0ü created_by own",
    "metadata": "{}",
    "id": "14125e12-0c11-5a56-8eef-30891ee0b54e",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": null,
    "status": "draft",
    "totals": "{}",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "82dcb742-c529-54de-88fa-af8eae65ad44",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-03"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "9ea4f8ec-ece2-5bd6-9003-c81e4efc9adc",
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
    "scope": "3ü scope own",
    "as_of_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status own",
    "totals": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "notes": "3ü notes own",
    "created_by": "3ü created_by own",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "8ab3ed44-cd60-5864-a01b-6e6eddd81470",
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
    "scope": "4ü scope own",
    "as_of_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status own",
    "totals": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "notes": "4ü notes own",
    "created_by": "4ü created_by own",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "c6d9aaa1-cab5-5888-b347-6a997faaf7db",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-01"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "0ü notes foreign",
    "created_by": "0ü created_by foreign",
    "metadata": "{}",
    "id": "09cefb8b-de68-56d0-b64f-3f727decf784",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": null,
    "status": "draft",
    "totals": "{}",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "55f3f442-ffe4-5375-9f98-4281c1a4f651",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-03"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "65d787d8-a224-5f77-b279-83ec81d31248",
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
    "scope": "3ü scope foreign",
    "as_of_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status foreign",
    "totals": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "notes": "3ü notes foreign",
    "created_by": "3ü created_by foreign",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "aad92a98-b60d-51d8-9b16-70b00650e919",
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
    "scope": "4ü scope foreign",
    "as_of_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status foreign",
    "totals": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "notes": "4ü notes foreign",
    "created_by": "4ü created_by foreign",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "36eb1519-e45e-51f7-bea3-51ae8cedcdf4",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-01"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "0ü notes archived",
    "created_by": "0ü created_by archived",
    "metadata": "{}",
    "id": "fd5065b0-1362-5c2f-ae95-40cb0a7fec22",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": null,
    "status": "draft",
    "totals": "{}",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "4c2e814a-2e75-55ef-a0c0-327726bf9386",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "Baseline inventory",
    "scope": "cradle_to_gate",
    "as_of_date": {
     "day": "2026-12-03"
    },
    "status": "draft",
    "totals": "{}",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "30563afc-9407-5260-856a-b45609d3732b",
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
    "scope": "3ü scope archived",
    "as_of_date": {
     "day": "2026-12-04"
    },
    "status": "3ü status archived",
    "totals": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "notes": "3ü notes archived",
    "created_by": "3ü created_by archived",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "9227e83e-6584-5f03-b816-8ca67344dfdf",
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
    "scope": "4ü scope archived",
    "as_of_date": {
     "day": "2026-12-05"
    },
    "status": "4ü status archived",
    "totals": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "notes": "4ü notes archived",
    "created_by": "4ü created_by archived",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "83128a36-0caa-5b74-a2c1-41324d5bc54c",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_epd_record": [
   {
    "epd_id": "0ü epd_id shared",
    "source": "custom",
    "material_class": "0ü material_class shared",
    "product_name": "0ü product_name shared",
    "manufacturer": "0ü manufacturer shared",
    "region": "",
    "declared_unit": "kg",
    "gwp_a1a3": {
     "decimal": "1.5"
    },
    "gwp_a4": {
     "decimal": "1.5"
    },
    "gwp_a5": {
     "decimal": "1.5"
    },
    "gwp_b_total": {
     "decimal": "1.5"
    },
    "gwp_c_total": {
     "decimal": "1.5"
    },
    "gwp_d_credits": {
     "decimal": "1.5"
    },
    "validity_until": {
     "day": "2026-12-01"
    },
    "document_url": "0ü document_url shared",
    "supplier_catalog_item_id": "9914312a-4de8-5427-ba89-9566b04175c5",
    "epd_format": "0ü epd_format sh",
    "tenant_id": "0ü tenant_id shared",
    "metadata": "{}",
    "id": "31483cdc-204e-5173-8f3d-4dac0cd43150",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "epd_id": "1ü epd_id shared",
    "source": "custom",
    "material_class": "1ü material_class shared",
    "product_name": "1ü product_name shared",
    "manufacturer": null,
    "region": "",
    "declared_unit": "kg",
    "gwp_a1a3": {
     "decimal": "0"
    },
    "gwp_a4": null,
    "gwp_a5": null,
    "gwp_b_total": null,
    "gwp_c_total": null,
    "gwp_d_credits": null,
    "validity_until": null,
    "document_url": null,
    "supplier_catalog_item_id": null,
    "epd_format": null,
    "tenant_id": null,
    "metadata": "{}",
    "id": "ee8b3e3f-9895-5842-bb0e-a77ce49ce699",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "epd_id": "2ü epd_id shared",
    "source": "custom",
    "material_class": "2ü material_class shared",
    "product_name": "2ü product_name shared",
    "manufacturer": "",
    "region": "",
    "declared_unit": "kg",
    "gwp_a1a3": {
     "decimal": "0"
    },
    "gwp_a4": {
     "decimal": "0"
    },
    "gwp_a5": {
     "decimal": "0"
    },
    "gwp_b_total": {
     "decimal": "0"
    },
    "gwp_c_total": {
     "decimal": "0"
    },
    "gwp_d_credits": {
     "decimal": "0"
    },
    "validity_until": {
     "day": "2026-12-03"
    },
    "document_url": "",
    "supplier_catalog_item_id": "34210c6a-d1dd-5abd-b38c-8d0f4c06251a",
    "epd_format": "",
    "tenant_id": "",
    "metadata": "{}",
    "id": "eefc4be8-07c4-530f-a845-d8ca4809d3b2",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "epd_id": "3ü epd_id shared",
    "source": "3ü source shared",
    "material_class": "3ü material_class shared",
    "product_name": "3ü product_name shared",
    "manufacturer": "3ü manufacturer shared",
    "region": "3ü regio",
    "declared_unit": "3ü declared_unit sha",
    "gwp_a1a3": {
     "decimal": "999999999999"
    },
    "gwp_a4": {
     "decimal": "999999999999"
    },
    "gwp_a5": {
     "decimal": "999999999999"
    },
    "gwp_b_total": {
     "decimal": "999999999999"
    },
    "gwp_c_total": {
     "decimal": "999999999999"
    },
    "gwp_d_credits": {
     "decimal": "999999999999"
    },
    "validity_until": {
     "day": "2026-12-04"
    },
    "document_url": "3ü document_url shared",
    "supplier_catalog_item_id": "5f8058d0-2c5b-59f3-ba71-a4b6e8ca36e1",
    "epd_format": "3ü epd_format sh",
    "tenant_id": "3ü tenant_id shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "c544fabd-86b8-5bbb-b7e3-a15a84752604",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "epd_id": "4ü epd_id shared",
    "source": "4ü source shared",
    "material_class": "4ü material_class shared",
    "product_name": "4ü product_name shared",
    "manufacturer": "4ü manufacturer shared",
    "region": "4ü regio",
    "declared_unit": "4ü declared_unit sha",
    "gwp_a1a3": {
     "decimal": "-0.01"
    },
    "gwp_a4": {
     "decimal": "-0.01"
    },
    "gwp_a5": {
     "decimal": "-0.01"
    },
    "gwp_b_total": {
     "decimal": "-0.01"
    },
    "gwp_c_total": {
     "decimal": "-0.01"
    },
    "gwp_d_credits": {
     "decimal": "-0.01"
    },
    "validity_until": {
     "day": "2026-12-05"
    },
    "document_url": "4ü document_url shared",
    "supplier_catalog_item_id": "94c25284-3714-5f01-aafb-f12deca349b5",
    "epd_format": "4ü epd_format sh",
    "tenant_id": "4ü tenant_id shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "02866c67-66fa-5d91-879f-336945c5d6e5",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_material_factor": [
   {
    "cost_item_id": "be0b73cb-101e-5b8b-8778-8a834d5aedf0",
    "epd_id": "31483cdc-204e-5173-8f3d-4dac0cd43150",
    "manual_override_factor": {
     "decimal": "1.5"
    },
    "unit_for_factor": "kg",
    "region": "",
    "last_reviewed_at": {
     "day": "2026-12-01"
    },
    "confidence": "medium",
    "factor_set": "0ü factor_set shared",
    "factor_set_year": 7,
    "notes": "0ü notes shared",
    "metadata": "{}",
    "id": "cff5a975-04e6-5068-bfae-70c8d811ea8d",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "cost_item_id": null,
    "epd_id": null,
    "manual_override_factor": null,
    "unit_for_factor": "kg",
    "region": "",
    "last_reviewed_at": null,
    "confidence": "medium",
    "factor_set": null,
    "factor_set_year": null,
    "notes": null,
    "metadata": "{}",
    "id": "f5c48d8e-5e86-5ef0-9fc3-414e0719aa17",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "cost_item_id": "8efdfde3-1c51-519c-945c-2e780b055994",
    "epd_id": "eefc4be8-07c4-530f-a845-d8ca4809d3b2",
    "manual_override_factor": {
     "decimal": "0"
    },
    "unit_for_factor": "kg",
    "region": "",
    "last_reviewed_at": {
     "day": "2026-12-03"
    },
    "confidence": "medium",
    "factor_set": "",
    "factor_set_year": 0,
    "notes": "",
    "metadata": "{}",
    "id": "2ae1d4e8-786e-53d8-a53b-4b8a9e3f3885",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "cost_item_id": "3cef895d-0911-5e74-9656-38cd279c0082",
    "epd_id": "c544fabd-86b8-5bbb-b7e3-a15a84752604",
    "manual_override_factor": {
     "decimal": "999999999999"
    },
    "unit_for_factor": "3ü unit_for_factor s",
    "region": "3ü regio",
    "last_reviewed_at": {
     "day": "2026-12-04"
    },
    "confidence": "3ü confidence sh",
    "factor_set": "3ü factor_set shared",
    "factor_set_year": 2147483647,
    "notes": "3ü notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "9b7fd5e5-a944-594c-99e6-d90bdddf65df",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "cost_item_id": "065d8b60-ccd7-5867-a293-4b61e5162b7d",
    "epd_id": "02866c67-66fa-5d91-879f-336945c5d6e5",
    "manual_override_factor": {
     "decimal": "-0.01"
    },
    "unit_for_factor": "4ü unit_for_factor s",
    "region": "4ü regio",
    "last_reviewed_at": {
     "day": "2026-12-05"
    },
    "confidence": "4ü confidence sh",
    "factor_set": "4ü factor_set shared",
    "factor_set_year": -3,
    "notes": "4ü notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "374a443a-9b23-57e1-866b-a48281749af9",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_embodied_entry": [
   {
    "inventory_id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "element_ref": "0ü element_ref shared",
    "element_id": "324d6f91-0b49-55a3-8c93-b6b9d741359d",
    "description": "",
    "quantity": {
     "decimal": "1.5"
    },
    "unit": "kg",
    "factor_id": "cff5a975-04e6-5068-bfae-70c8d811ea8d",
    "factor_value_used": {
     "decimal": "1.5"
    },
    "carbon_kg": {
     "decimal": "1.5"
    },
    "stage": "a1a3",
    "source": "manual",
    "match_confidence": "0ü match_confide",
    "data_quality": "calculated",
    "metadata": "{}",
    "id": "ea577f6c-7aeb-5357-978f-5ff3c58263ca",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inventory_id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "element_ref": null,
    "element_id": null,
    "description": "",
    "quantity": {
     "decimal": "0"
    },
    "unit": "kg",
    "factor_id": null,
    "factor_value_used": {
     "decimal": "0"
    },
    "carbon_kg": {
     "decimal": "0"
    },
    "stage": "a1a3",
    "source": "manual",
    "match_confidence": null,
    "data_quality": "calculated",
    "metadata": "{}",
    "id": "a1b88c5b-4eaa-5ecb-864f-ced2ec747bf7",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inventory_id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
    "element_ref": "",
    "element_id": "40ff0c55-5812-5762-b32e-f2cd7a1c694c",
    "description": "",
    "quantity": {
     "decimal": "0"
    },
    "unit": "kg",
    "factor_id": "2ae1d4e8-786e-53d8-a53b-4b8a9e3f3885",
    "factor_value_used": {
     "decimal": "0"
    },
    "carbon_kg": {
     "decimal": "0"
    },
    "stage": "a1a3",
    "source": "manual",
    "match_confidence": "",
    "data_quality": "calculated",
    "metadata": "{}",
    "id": "e0af91d6-dc18-5b1e-9589-ae984ac8a8e6",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inventory_id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
    "element_ref": "3ü element_ref shared",
    "element_id": "77cdd3cd-b00a-5dec-9f65-57392c9050f6",
    "description": "3ü description shared",
    "quantity": {
     "decimal": "999999999999"
    },
    "unit": "3ü unit shared",
    "factor_id": "9b7fd5e5-a944-594c-99e6-d90bdddf65df",
    "factor_value_used": {
     "decimal": "999999999999"
    },
    "carbon_kg": {
     "decimal": "999999999999"
    },
    "stage": "3ü stage",
    "source": "3ü source shared",
    "match_confidence": "3ü match_confide",
    "data_quality": "3ü data_quality ",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "fdb27d45-7460-55fd-bbf1-ba4589a12e61",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inventory_id": "03241422-ec3e-5336-8d07-520ace38119f",
    "element_ref": "4ü element_ref shared",
    "element_id": "dcd0d7a6-3947-5ba9-8eb7-80617d07a49a",
    "description": "4ü description shared",
    "quantity": {
     "decimal": "-0.01"
    },
    "unit": "4ü unit shared",
    "factor_id": "374a443a-9b23-57e1-866b-a48281749af9",
    "factor_value_used": {
     "decimal": "-0.01"
    },
    "carbon_kg": {
     "decimal": "-0.01"
    },
    "stage": "4ü stage",
    "source": "4ü source shared",
    "match_confidence": "4ü match_confide",
    "data_quality": "4ü data_quality ",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "d2ecca4c-c9fd-5354-beb8-32f538c85e3e",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_lcc_entry": [
   {
    "inventory_id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "element_id": "324d6f91-0b49-55a3-8c93-b6b9d741359d",
    "element_ref": "0ü element_ref shared",
    "description": "",
    "category": "",
    "currency": "EUR",
    "capex": {
     "decimal": "1.5"
    },
    "annual_opex": {
     "decimal": "1.5"
    },
    "replacement_cost": {
     "decimal": "1.5"
    },
    "service_life_years": 7,
    "eol_cost": {
     "decimal": "1.5"
    },
    "discount_rate": {
     "decimal": "1.5"
    },
    "study_period_years": 7,
    "capex_pv": {
     "decimal": "1.5"
    },
    "opex_pv": {
     "decimal": "1.5"
    },
    "replacement_pv": {
     "decimal": "1.5"
    },
    "replacement_count": 7,
    "eol_pv": {
     "decimal": "1.5"
    },
    "whole_life_cost": {
     "decimal": "1.5"
    },
    "source": "modelled",
    "confidence": "0ü confidence sh",
    "status": "draft",
    "assumptions": "0ü assumptions shared",
    "metadata": "{}",
    "id": "7fbd8669-4dc8-5145-b4d6-97d8fe8e6a4f",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inventory_id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "element_id": null,
    "element_ref": null,
    "description": "",
    "category": "",
    "currency": "EUR",
    "capex": {
     "decimal": "0"
    },
    "annual_opex": {
     "decimal": "0"
    },
    "replacement_cost": {
     "decimal": "0"
    },
    "service_life_years": 0,
    "eol_cost": {
     "decimal": "0"
    },
    "discount_rate": {
     "decimal": "0"
    },
    "study_period_years": 0,
    "capex_pv": {
     "decimal": "0"
    },
    "opex_pv": {
     "decimal": "0"
    },
    "replacement_pv": {
     "decimal": "0"
    },
    "replacement_count": 0,
    "eol_pv": {
     "decimal": "0"
    },
    "whole_life_cost": {
     "decimal": "0"
    },
    "source": "modelled",
    "confidence": null,
    "status": "draft",
    "assumptions": null,
    "metadata": "{}",
    "id": "fa027680-0392-5570-95df-1c938091c2c1",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inventory_id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
    "element_id": "40ff0c55-5812-5762-b32e-f2cd7a1c694c",
    "element_ref": "",
    "description": "",
    "category": "",
    "currency": "EUR",
    "capex": {
     "decimal": "0"
    },
    "annual_opex": {
     "decimal": "0"
    },
    "replacement_cost": {
     "decimal": "0"
    },
    "service_life_years": 0,
    "eol_cost": {
     "decimal": "0"
    },
    "discount_rate": {
     "decimal": "0"
    },
    "study_period_years": 0,
    "capex_pv": {
     "decimal": "0"
    },
    "opex_pv": {
     "decimal": "0"
    },
    "replacement_pv": {
     "decimal": "0"
    },
    "replacement_count": 0,
    "eol_pv": {
     "decimal": "0"
    },
    "whole_life_cost": {
     "decimal": "0"
    },
    "source": "modelled",
    "confidence": "",
    "status": "draft",
    "assumptions": "",
    "metadata": "{}",
    "id": "2d60ba29-c631-54be-9cd4-353282f432a0",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inventory_id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
    "element_id": "77cdd3cd-b00a-5dec-9f65-57392c9050f6",
    "element_ref": "3ü element_ref shared",
    "description": "3ü description shared",
    "category": "3ü category shared",
    "currency": "3ü curre",
    "capex": {
     "decimal": "99999999999999"
    },
    "annual_opex": {
     "decimal": "99999999999999"
    },
    "replacement_cost": {
     "decimal": "99999999999999"
    },
    "service_life_years": 2147483647,
    "eol_cost": {
     "decimal": "99999999999999"
    },
    "discount_rate": {
     "decimal": "999"
    },
    "study_period_years": 2147483647,
    "capex_pv": {
     "decimal": "99999999999999"
    },
    "opex_pv": {
     "decimal": "99999999999999"
    },
    "replacement_pv": {
     "decimal": "99999999999999"
    },
    "replacement_count": 2147483647,
    "eol_pv": {
     "decimal": "99999999999999"
    },
    "whole_life_cost": {
     "decimal": "99999999999999"
    },
    "source": "3ü source shared",
    "confidence": "3ü confidence sh",
    "status": "3ü status shared",
    "assumptions": "3ü assumptions shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "09cc2515-3c4b-5685-bef5-e5f97f66da95",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inventory_id": "03241422-ec3e-5336-8d07-520ace38119f",
    "element_id": "dcd0d7a6-3947-5ba9-8eb7-80617d07a49a",
    "element_ref": "4ü element_ref shared",
    "description": "4ü description shared",
    "category": "4ü category shared",
    "currency": "4ü curre",
    "capex": {
     "decimal": "-0.01"
    },
    "annual_opex": {
     "decimal": "-0.01"
    },
    "replacement_cost": {
     "decimal": "-0.01"
    },
    "service_life_years": -3,
    "eol_cost": {
     "decimal": "-0.01"
    },
    "discount_rate": {
     "decimal": "-0.01"
    },
    "study_period_years": -3,
    "capex_pv": {
     "decimal": "-0.01"
    },
    "opex_pv": {
     "decimal": "-0.01"
    },
    "replacement_pv": {
     "decimal": "-0.01"
    },
    "replacement_count": -3,
    "eol_pv": {
     "decimal": "-0.01"
    },
    "whole_life_cost": {
     "decimal": "-0.01"
    },
    "source": "4ü source shared",
    "confidence": "4ü confidence sh",
    "status": "4ü status shared",
    "assumptions": "4ü assumptions shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "65d589ef-57b0-54f4-8053-90dd8378ae2f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_operational_entry": [
   {
    "inventory_id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "element_id": "324d6f91-0b49-55a3-8c93-b6b9d741359d",
    "element_ref": "0ü element_ref shared",
    "system": "whole_building",
    "description": "",
    "end_use": "regulated",
    "energy_source": "modelled_intensity",
    "annual_energy_kwh": {
     "decimal": "1.5"
    },
    "grid_country": "",
    "grid_year": 7,
    "grid_factor_kg_co2e_per_kwh": {
     "decimal": "1.5"
    },
    "study_period_years": 7,
    "annual_carbon_kg": {
     "decimal": "1.5"
    },
    "carbon_kg": {
     "decimal": "1.5"
    },
    "stage": "b6",
    "source": "modelled",
    "match_confidence": "0ü match_confide",
    "status": "draft",
    "assumptions": "0ü assumptions shared",
    "metadata": "{}",
    "id": "42ee97e7-10c3-5fdb-ae50-892cc63b7f01",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inventory_id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "element_id": null,
    "element_ref": null,
    "system": "whole_building",
    "description": "",
    "end_use": "regulated",
    "energy_source": "modelled_intensity",
    "annual_energy_kwh": {
     "decimal": "0"
    },
    "grid_country": "",
    "grid_year": null,
    "grid_factor_kg_co2e_per_kwh": {
     "decimal": "0"
    },
    "study_period_years": 0,
    "annual_carbon_kg": {
     "decimal": "0"
    },
    "carbon_kg": {
     "decimal": "0"
    },
    "stage": "b6",
    "source": "modelled",
    "match_confidence": null,
    "status": "draft",
    "assumptions": null,
    "metadata": "{}",
    "id": "86fa9dd0-6c33-584d-9e49-1df4f1c99fc5",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inventory_id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
    "element_id": "40ff0c55-5812-5762-b32e-f2cd7a1c694c",
    "element_ref": "",
    "system": "whole_building",
    "description": "",
    "end_use": "regulated",
    "energy_source": "modelled_intensity",
    "annual_energy_kwh": {
     "decimal": "0"
    },
    "grid_country": "",
    "grid_year": 0,
    "grid_factor_kg_co2e_per_kwh": {
     "decimal": "0"
    },
    "study_period_years": 0,
    "annual_carbon_kg": {
     "decimal": "0"
    },
    "carbon_kg": {
     "decimal": "0"
    },
    "stage": "b6",
    "source": "modelled",
    "match_confidence": "",
    "status": "draft",
    "assumptions": "",
    "metadata": "{}",
    "id": "06f3461c-c0f3-5e12-bdff-f8eaf2054be8",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inventory_id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
    "element_id": "77cdd3cd-b00a-5dec-9f65-57392c9050f6",
    "element_ref": "3ü element_ref shared",
    "system": "3ü system shared",
    "description": "3ü description shared",
    "end_use": "3ü end_use shared",
    "energy_source": "3ü energy_source shared",
    "annual_energy_kwh": {
     "decimal": "999999999999"
    },
    "grid_country": "3ü grid_",
    "grid_year": 2147483647,
    "grid_factor_kg_co2e_per_kwh": {
     "decimal": "999999999999"
    },
    "study_period_years": 2147483647,
    "annual_carbon_kg": {
     "decimal": "999999999999"
    },
    "carbon_kg": {
     "decimal": "999999999999"
    },
    "stage": "3ü stage",
    "source": "3ü source shared",
    "match_confidence": "3ü match_confide",
    "status": "3ü status shared",
    "assumptions": "3ü assumptions shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "92de12d6-5029-5c73-a84e-c875ee22a00a",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inventory_id": "03241422-ec3e-5336-8d07-520ace38119f",
    "element_id": "dcd0d7a6-3947-5ba9-8eb7-80617d07a49a",
    "element_ref": "4ü element_ref shared",
    "system": "4ü system shared",
    "description": "4ü description shared",
    "end_use": "4ü end_use shared",
    "energy_source": "4ü energy_source shared",
    "annual_energy_kwh": {
     "decimal": "-0.01"
    },
    "grid_country": "4ü grid_",
    "grid_year": -3,
    "grid_factor_kg_co2e_per_kwh": {
     "decimal": "-0.01"
    },
    "study_period_years": -3,
    "annual_carbon_kg": {
     "decimal": "-0.01"
    },
    "carbon_kg": {
     "decimal": "-0.01"
    },
    "stage": "4ü stage",
    "source": "4ü source shared",
    "match_confidence": "4ü match_confide",
    "status": "4ü status shared",
    "assumptions": "4ü assumptions shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "eabb1e41-cf03-5bea-83e9-7faced65b810",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_scope1_entry": [
   {
    "inventory_id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "period_start": {
     "day": "2026-12-01"
    },
    "period_end": {
     "day": "2026-12-01"
    },
    "fuel_type": "diesel",
    "litres_or_m3": {
     "decimal": "1.5"
    },
    "emission_factor_kg_co2e_per_unit": {
     "decimal": "1.5"
    },
    "total_co2e_kg": {
     "decimal": "1.5"
    },
    "source": "manual",
    "source_ref": "f64c63f9-64fe-5bba-8ab0-e760dd7471af",
    "data_quality": "calculated",
    "notes": "0ü notes shared",
    "metadata": "{}",
    "id": "0c6de8f5-1c20-54c0-9a09-b55dd8d78ef4",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inventory_id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "period_start": {
     "day": "2026-12-02"
    },
    "period_end": {
     "day": "2026-12-02"
    },
    "fuel_type": "diesel",
    "litres_or_m3": {
     "decimal": "0"
    },
    "emission_factor_kg_co2e_per_unit": {
     "decimal": "0"
    },
    "total_co2e_kg": {
     "decimal": "0"
    },
    "source": "manual",
    "source_ref": null,
    "data_quality": "calculated",
    "notes": null,
    "metadata": "{}",
    "id": "22014013-e5de-5993-9b98-6009a54ee2da",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inventory_id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
    "period_start": {
     "day": "2026-12-03"
    },
    "period_end": {
     "day": "2026-12-03"
    },
    "fuel_type": "diesel",
    "litres_or_m3": {
     "decimal": "0"
    },
    "emission_factor_kg_co2e_per_unit": {
     "decimal": "0"
    },
    "total_co2e_kg": {
     "decimal": "0"
    },
    "source": "manual",
    "source_ref": "07270513-ec27-5e4b-bef3-90b4735f7d52",
    "data_quality": "calculated",
    "notes": "",
    "metadata": "{}",
    "id": "4baf48b2-84bb-5ea8-aaca-b371de540922",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inventory_id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
    "period_start": {
     "day": "2026-12-04"
    },
    "period_end": {
     "day": "2026-12-04"
    },
    "fuel_type": "3ü fuel_type shared",
    "litres_or_m3": {
     "decimal": "999999999999"
    },
    "emission_factor_kg_co2e_per_unit": {
     "decimal": "999999999999"
    },
    "total_co2e_kg": {
     "decimal": "999999999999"
    },
    "source": "3ü source shared",
    "source_ref": "8a831df4-0118-55ba-9090-2de717fbcef7",
    "data_quality": "3ü data_quality ",
    "notes": "3ü notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "81ff6b73-9fa3-5902-abe5-c11b45b29467",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inventory_id": "03241422-ec3e-5336-8d07-520ace38119f",
    "period_start": {
     "day": "2026-12-05"
    },
    "period_end": {
     "day": "2026-12-05"
    },
    "fuel_type": "4ü fuel_type shared",
    "litres_or_m3": {
     "decimal": "-0.01"
    },
    "emission_factor_kg_co2e_per_unit": {
     "decimal": "-0.01"
    },
    "total_co2e_kg": {
     "decimal": "-0.01"
    },
    "source": "4ü source shared",
    "source_ref": "48b65d2e-7809-5218-8400-dd9971f741c1",
    "data_quality": "4ü data_quality ",
    "notes": "4ü notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "8830becd-8a28-5749-922a-b746818dfacc",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_scope2_entry": [
   {
    "inventory_id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "period_start": {
     "day": "2026-12-01"
    },
    "period_end": {
     "day": "2026-12-01"
    },
    "energy_type": "grid_electricity",
    "kwh": {
     "decimal": "1.5"
    },
    "emission_factor_kg_co2e_per_kwh": {
     "decimal": "1.5"
    },
    "market_or_location": "location",
    "total_co2e_kg": {
     "decimal": "1.5"
    },
    "supplier_name": "0ü supplier_name shared",
    "data_quality": "calculated",
    "notes": "0ü notes shared",
    "metadata": "{}",
    "id": "472ddfcf-fcc5-55f1-9d1b-6345ae999a0c",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inventory_id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "period_start": {
     "day": "2026-12-02"
    },
    "period_end": {
     "day": "2026-12-02"
    },
    "energy_type": "grid_electricity",
    "kwh": {
     "decimal": "0"
    },
    "emission_factor_kg_co2e_per_kwh": {
     "decimal": "0"
    },
    "market_or_location": "location",
    "total_co2e_kg": {
     "decimal": "0"
    },
    "supplier_name": null,
    "data_quality": "calculated",
    "notes": null,
    "metadata": "{}",
    "id": "415caee8-1b72-5e22-834f-67d3067e84b3",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inventory_id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
    "period_start": {
     "day": "2026-12-03"
    },
    "period_end": {
     "day": "2026-12-03"
    },
    "energy_type": "grid_electricity",
    "kwh": {
     "decimal": "0"
    },
    "emission_factor_kg_co2e_per_kwh": {
     "decimal": "0"
    },
    "market_or_location": "location",
    "total_co2e_kg": {
     "decimal": "0"
    },
    "supplier_name": "",
    "data_quality": "calculated",
    "notes": "",
    "metadata": "{}",
    "id": "a2f6ee6c-fcd4-5974-8991-275ffb85ff9b",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inventory_id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
    "period_start": {
     "day": "2026-12-04"
    },
    "period_end": {
     "day": "2026-12-04"
    },
    "energy_type": "3ü energy_type shared",
    "kwh": {
     "decimal": "999999999999"
    },
    "emission_factor_kg_co2e_per_kwh": {
     "decimal": "999999999999"
    },
    "market_or_location": "3ü market_or_loc",
    "total_co2e_kg": {
     "decimal": "999999999999"
    },
    "supplier_name": "3ü supplier_name shared",
    "data_quality": "3ü data_quality ",
    "notes": "3ü notes shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "52b42307-634a-5f26-ba76-543ccc1681a7",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inventory_id": "03241422-ec3e-5336-8d07-520ace38119f",
    "period_start": {
     "day": "2026-12-05"
    },
    "period_end": {
     "day": "2026-12-05"
    },
    "energy_type": "4ü energy_type shared",
    "kwh": {
     "decimal": "-0.01"
    },
    "emission_factor_kg_co2e_per_kwh": {
     "decimal": "-0.01"
    },
    "market_or_location": "4ü market_or_loc",
    "total_co2e_kg": {
     "decimal": "-0.01"
    },
    "supplier_name": "4ü supplier_name shared",
    "data_quality": "4ü data_quality ",
    "notes": "4ü notes shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "969d41c2-c5bd-5052-b44f-d0c61591afb5",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_scope3_entry": [
   {
    "inventory_id": "8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
    "period_start": {
     "day": "2026-12-01"
    },
    "period_end": {
     "day": "2026-12-01"
    },
    "category": "transport_upstream",
    "description": "",
    "activity_data": {
     "decimal": "1.5"
    },
    "activity_unit": "tkm",
    "emission_factor": {
     "decimal": "1.5"
    },
    "total_co2e_kg": {
     "decimal": "1.5"
    },
    "data_quality": "calculated",
    "metadata": "{}",
    "id": "28cfcdc4-c2d8-5d0d-bff3-10e7e5b10a56",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "inventory_id": "fb18ab28-af83-5a37-a366-7ce1140418a1",
    "period_start": {
     "day": "2026-12-02"
    },
    "period_end": {
     "day": "2026-12-02"
    },
    "category": "transport_upstream",
    "description": "",
    "activity_data": {
     "decimal": "0"
    },
    "activity_unit": "tkm",
    "emission_factor": {
     "decimal": "0"
    },
    "total_co2e_kg": {
     "decimal": "0"
    },
    "data_quality": "calculated",
    "metadata": "{}",
    "id": "aaafa107-23de-50d9-81a4-bc69b4577650",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "inventory_id": "83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
    "period_start": {
     "day": "2026-12-03"
    },
    "period_end": {
     "day": "2026-12-03"
    },
    "category": "transport_upstream",
    "description": "",
    "activity_data": {
     "decimal": "0"
    },
    "activity_unit": "tkm",
    "emission_factor": {
     "decimal": "0"
    },
    "total_co2e_kg": {
     "decimal": "0"
    },
    "data_quality": "calculated",
    "metadata": "{}",
    "id": "4d6625a1-5398-5ffc-9142-d2b80df2adef",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "inventory_id": "5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
    "period_start": {
     "day": "2026-12-04"
    },
    "period_end": {
     "day": "2026-12-04"
    },
    "category": "3ü category shared",
    "description": "3ü description shared",
    "activity_data": {
     "decimal": "999999999999"
    },
    "activity_unit": "3ü activity_unit shared",
    "emission_factor": {
     "decimal": "999999999999"
    },
    "total_co2e_kg": {
     "decimal": "999999999999"
    },
    "data_quality": "3ü data_quality ",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "0b331788-1754-5063-9cf9-76504c35f288",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "inventory_id": "03241422-ec3e-5336-8d07-520ace38119f",
    "period_start": {
     "day": "2026-12-05"
    },
    "period_end": {
     "day": "2026-12-05"
    },
    "category": "4ü category shared",
    "description": "4ü description shared",
    "activity_data": {
     "decimal": "-0.01"
    },
    "activity_unit": "4ü activity_unit shared",
    "emission_factor": {
     "decimal": "-0.01"
    },
    "total_co2e_kg": {
     "decimal": "-0.01"
    },
    "data_quality": "4ü data_quality ",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "9f74f325-3421-522e-9be6-ddcf1f80d30f",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_company_report": [
   {
    "reporting_year": 7,
    "template": "esrs_e1",
    "company_name": "",
    "net_revenue": {
     "decimal": "1.5"
    },
    "currency": "",
    "status": "draft",
    "datapoints": "{}",
    "audit": "{}",
    "created_by": "0ü created_by shared",
    "id": "ad7dbbb5-cfb2-5a5c-afb5-10bb5ff08b38",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "reporting_year": 0,
    "template": "esrs_e1",
    "company_name": "",
    "net_revenue": {
     "decimal": "0"
    },
    "currency": "",
    "status": "draft",
    "datapoints": "{}",
    "audit": "{}",
    "created_by": null,
    "id": "c5d61237-afc6-53d5-a72a-066481eb93d9",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "reporting_year": 0,
    "template": "esrs_e1",
    "company_name": "",
    "net_revenue": {
     "decimal": "0"
    },
    "currency": "",
    "status": "draft",
    "datapoints": "{}",
    "audit": "{}",
    "created_by": "",
    "id": "56350016-de3d-5268-bbac-3fdac8baec3a",
    "created_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-03-28T02:59:59+00:00"
    }
   },
   {
    "reporting_year": 2147483647,
    "template": "3ü template shared",
    "company_name": "3ü company_name shared",
    "net_revenue": {
     "decimal": "999999999999999999"
    },
    "currency": "3ü ",
    "status": "3ü status shared",
    "datapoints": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "audit": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "created_by": "3ü created_by shared",
    "id": "d83e28a2-09a6-5f02-9614-3c5b7b79ff16",
    "created_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    },
    "updated_at": {
     "moment": "2026-04-28T03:59:59.000120+00:00"
    }
   },
   {
    "reporting_year": -3,
    "template": "4ü template shared",
    "company_name": "4ü company_name shared",
    "net_revenue": {
     "decimal": "-0.01"
    },
    "currency": "4ü ",
    "status": "4ü status shared",
    "datapoints": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "audit": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "created_by": "4ü created_by shared",
    "id": "6b48f4f5-a50e-5f34-9b81-dac91fa803fb",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   }
  ],
  "oe_carbon_target": [
   {
    "project_id": "{shared}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "1.5"
    },
    "target_value": {
     "decimal": "1.5"
    },
    "baseline_year": 7,
    "target_year": 7,
    "scope_set": "[]",
    "status": "active",
    "notes": "0ü notes shared",
    "created_by": "0ü created_by shared",
    "metadata": "{}",
    "id": "367f47f9-a399-5223-901b-c6dc75f11c5a",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "cd328b26-c2e0-5abf-aaa1-93c39495be07",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{shared}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "49759a74-3451-5ae1-888a-1692be656b42",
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
    "target_type": "3ü target_type shared",
    "baseline_value": {
     "decimal": "999999999999"
    },
    "target_value": {
     "decimal": "999999999999"
    },
    "baseline_year": 2147483647,
    "target_year": 2147483647,
    "scope_set": "[\"b\", \"ä\", \"\"]",
    "status": "3ü status shared",
    "notes": "3ü notes shared",
    "created_by": "3ü created_by shared",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "64397612-d6bb-5c0d-a624-5ec73db8def8",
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
    "target_type": "4ü target_type shared",
    "baseline_value": {
     "decimal": "-0.01"
    },
    "target_value": {
     "decimal": "-0.01"
    },
    "baseline_year": -3,
    "target_year": -3,
    "scope_set": "[]",
    "status": "4ü status shared",
    "notes": "4ü notes shared",
    "created_by": "4ü created_by shared",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "df66d854-0f70-5887-b9e2-5c622d3fcdc3",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "1.5"
    },
    "target_value": {
     "decimal": "1.5"
    },
    "baseline_year": 7,
    "target_year": 7,
    "scope_set": "[]",
    "status": "active",
    "notes": "0ü notes own",
    "created_by": "0ü created_by own",
    "metadata": "{}",
    "id": "c323c7ca-8e0b-564c-909a-0f4d4b6416bf",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "fbb41278-5df7-5ab9-952e-19793e3f4f77",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{own}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "425474a6-b9fa-5286-a6fd-b732791e7917",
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
    "target_type": "3ü target_type own",
    "baseline_value": {
     "decimal": "999999999999"
    },
    "target_value": {
     "decimal": "999999999999"
    },
    "baseline_year": 2147483647,
    "target_year": 2147483647,
    "scope_set": "[\"b\", \"ä\", \"\"]",
    "status": "3ü status own",
    "notes": "3ü notes own",
    "created_by": "3ü created_by own",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "318e0e93-002c-54ab-aae2-006ef78113a0",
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
    "target_type": "4ü target_type own",
    "baseline_value": {
     "decimal": "-0.01"
    },
    "target_value": {
     "decimal": "-0.01"
    },
    "baseline_year": -3,
    "target_year": -3,
    "scope_set": "[]",
    "status": "4ü status own",
    "notes": "4ü notes own",
    "created_by": "4ü created_by own",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "7f041d64-9220-570c-895c-fba6eb01aad1",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "1.5"
    },
    "target_value": {
     "decimal": "1.5"
    },
    "baseline_year": 7,
    "target_year": 7,
    "scope_set": "[]",
    "status": "active",
    "notes": "0ü notes foreign",
    "created_by": "0ü created_by foreign",
    "metadata": "{}",
    "id": "0cd2893a-6616-59de-8539-2b8a5799a531",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "78b7db5b-6eac-5231-865b-5cbf6746cb83",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{foreign}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "dcfc7e2d-318b-5ae1-b4ad-be9fbeebe9a4",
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
    "target_type": "3ü target_type foreign",
    "baseline_value": {
     "decimal": "999999999999"
    },
    "target_value": {
     "decimal": "999999999999"
    },
    "baseline_year": 2147483647,
    "target_year": 2147483647,
    "scope_set": "[\"b\", \"ä\", \"\"]",
    "status": "3ü status foreig",
    "notes": "3ü notes foreign",
    "created_by": "3ü created_by foreign",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "870c4b35-a989-5a4f-8ed3-152729c0794a",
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
    "target_type": "4ü target_type foreign",
    "baseline_value": {
     "decimal": "-0.01"
    },
    "target_value": {
     "decimal": "-0.01"
    },
    "baseline_year": -3,
    "target_year": -3,
    "scope_set": "[]",
    "status": "4ü status foreig",
    "notes": "4ü notes foreign",
    "created_by": "4ü created_by foreign",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "a4fa22c1-5182-5b1f-9bb9-78e028732717",
    "created_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-05-28T04:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "1.5"
    },
    "target_value": {
     "decimal": "1.5"
    },
    "baseline_year": 7,
    "target_year": 7,
    "scope_set": "[]",
    "status": "active",
    "notes": "0ü notes archived",
    "created_by": "0ü created_by archived",
    "metadata": "{}",
    "id": "db2e879f-06be-54fe-a682-c1f19d78ab37",
    "created_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-01-28T00:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": null,
    "created_by": null,
    "metadata": "{}",
    "id": "167e2129-5ba0-5150-9725-971756788ad9",
    "created_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    },
    "updated_at": {
     "moment": "2026-02-28T01:59:59+00:00"
    }
   },
   {
    "project_id": "{archived}",
    "name": "",
    "target_type": "absolute",
    "baseline_value": {
     "decimal": "0"
    },
    "target_value": {
     "decimal": "0"
    },
    "baseline_year": 0,
    "target_year": 0,
    "scope_set": "[]",
    "status": "active",
    "notes": "",
    "created_by": "",
    "metadata": "{}",
    "id": "a0451cad-1fd0-51a5-a582-9aabbf304f49",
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
    "target_type": "3ü target_type archived",
    "baseline_value": {
     "decimal": "999999999999"
    },
    "target_value": {
     "decimal": "999999999999"
    },
    "baseline_year": 2147483647,
    "target_year": 2147483647,
    "scope_set": "[\"b\", \"ä\", \"\"]",
    "status": "3ü status archiv",
    "notes": "3ü notes archived",
    "created_by": "3ü created_by archived",
    "metadata": "{\"z\": 1, \"ä\": [null, true, -2.50]}",
    "id": "37b2f124-8b8e-5b9b-ad2c-9ee8ba7eb4b6",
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
    "target_type": "4ü target_type archived",
    "baseline_value": {
     "decimal": "-0.01"
    },
    "target_value": {
     "decimal": "-0.01"
    },
    "baseline_year": -3,
    "target_year": -3,
    "scope_set": "[]",
    "status": "4ü status archiv",
    "notes": "4ü notes archived",
    "created_by": "4ü created_by archived",
    "metadata": "{\"b\": {\"y\": \"ß\", \"a\": 0}}",
    "id": "7a14cc19-cf13-5edc-8bda-38d99f381edb",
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
   "name": "list_inventories: all rows",
   "path": "/api/v1/carbon/inventories?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: offset = 0",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: offset = 2",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: offset = 1000",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: bad offset='-1'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad offset='x'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad offset='1.5'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad offset=''",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: limit = 1",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: limit = 2",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: limit = 500",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: bad limit='0'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad limit='501'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad limit='x'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad limit='1.5'",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: bad limit=''",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_inventories: second page of one",
   "path": "/api/v1/carbon/inventories?project_id={shared}&limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: behind the last page",
   "path": "/api/v1/carbon/inventories?project_id={shared}&offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_inventories: an unknown parameter",
   "path": "/api/v1/carbon/inventories?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_inventory: row 0",
   "path": "/api/v1/carbon/inventories/8b5afade-c857-5ecd-b8d4-b7eae93ba8b4",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_inventory: row 1",
   "path": "/api/v1/carbon/inventories/fb18ab28-af83-5a37-a366-7ce1140418a1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_inventory: row 2",
   "path": "/api/v1/carbon/inventories/83bccce2-0cf6-5bdf-a87a-9d4e9c0911cd",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_inventory: row 3",
   "path": "/api/v1/carbon/inventories/5f8cc4a5-f390-51ae-8ddf-e8d763b61e77",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_inventory: row 4",
   "path": "/api/v1/carbon/inventories/03241422-ec3e-5336-8d07-520ace38119f",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_inventory: a row of a foreign project",
   "path": "/api/v1/carbon/inventories/14125e12-0c11-5a56-8eef-30891ee0b54e",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_inventory: an unknown id",
   "path": "/api/v1/carbon/inventories/6d451e3c-65ac-5649-ac60-f3f39f602341",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_inventory: no id",
   "path": "/api/v1/carbon/inventories/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_inventory: an unknown parameter",
   "path": "/api/v1/carbon/inventories/8b5afade-c857-5ecd-b8d4-b7eae93ba8b4?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: row 0",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: row 1",
   "path": "/api/v1/carbon/inventories/a1b88c5b-4eaa-5ecb-864f-ced2ec747bf7/embodied",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: row 2",
   "path": "/api/v1/carbon/inventories/e0af91d6-dc18-5b1e-9589-ae984ac8a8e6/embodied",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: row 3",
   "path": "/api/v1/carbon/inventories/fdb27d45-7460-55fd-bbf1-ba4589a12e61/embodied",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: row 4",
   "path": "/api/v1/carbon/inventories/d2ecca4c-c9fd-5354-beb8-32f538c85e3e/embodied",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: an unknown id",
   "path": "/api/v1/carbon/inventories/d3a2136c-d4cf-5f5e-8a78-3194166dadc3/embodied",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_embodied: no id",
   "path": "/api/v1/carbon/inventories/nothing/embodied",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_embodied: stage = 'a1a3'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?stage=a1a3",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: stage = 'ü'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?stage=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: stage = 'no such text'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?stage=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: stage = '%'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?stage=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: stage = ''",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?stage=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: offset = 0",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: offset = 2",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: offset = 1000",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: bad offset='-1'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad offset='x'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad offset='1.5'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad offset=''",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: limit = 1",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: limit = 2",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: limit = 2000",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=2000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: bad limit='0'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad limit='2001'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=2001",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad limit='x'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad limit='1.5'",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: bad limit=''",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_embodied: second page of one",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: behind the last page",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_embodied: an unknown parameter",
   "path": "/api/v1/carbon/inventories/ea577f6c-7aeb-5357-978f-5ff3c58263ca/embodied?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_life_cycle_cost: row 0",
   "path": "/api/v1/carbon/inventories/7fbd8669-4dc8-5145-b4d6-97d8fe8e6a4f/life-cycle-cost",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_life_cycle_cost: row 1",
   "path": "/api/v1/carbon/inventories/fa027680-0392-5570-95df-1c938091c2c1/life-cycle-cost",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_life_cycle_cost: row 2",
   "path": "/api/v1/carbon/inventories/2d60ba29-c631-54be-9cd4-353282f432a0/life-cycle-cost",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_life_cycle_cost: row 3",
   "path": "/api/v1/carbon/inventories/09cc2515-3c4b-5685-bef5-e5f97f66da95/life-cycle-cost",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_life_cycle_cost: row 4",
   "path": "/api/v1/carbon/inventories/65d589ef-57b0-54f4-8053-90dd8378ae2f/life-cycle-cost",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_life_cycle_cost: an unknown id",
   "path": "/api/v1/carbon/inventories/fda6161e-f932-594c-b4cd-f0686c250bdf/life-cycle-cost",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_life_cycle_cost: no id",
   "path": "/api/v1/carbon/inventories/nothing/life-cycle-cost",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_life_cycle_cost: an unknown parameter",
   "path": "/api/v1/carbon/inventories/7fbd8669-4dc8-5145-b4d6-97d8fe8e6a4f/life-cycle-cost?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_operational_carbon: row 0",
   "path": "/api/v1/carbon/inventories/42ee97e7-10c3-5fdb-ae50-892cc63b7f01/operational-carbon",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_operational_carbon: row 1",
   "path": "/api/v1/carbon/inventories/86fa9dd0-6c33-584d-9e49-1df4f1c99fc5/operational-carbon",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_operational_carbon: row 2",
   "path": "/api/v1/carbon/inventories/06f3461c-c0f3-5e12-bdff-f8eaf2054be8/operational-carbon",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_operational_carbon: row 3",
   "path": "/api/v1/carbon/inventories/92de12d6-5029-5c73-a84e-c875ee22a00a/operational-carbon",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_operational_carbon: row 4",
   "path": "/api/v1/carbon/inventories/eabb1e41-cf03-5bea-83e9-7faced65b810/operational-carbon",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_operational_carbon: an unknown id",
   "path": "/api/v1/carbon/inventories/20db808c-6c9c-5989-9e6f-c721aea88b82/operational-carbon",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_operational_carbon: no id",
   "path": "/api/v1/carbon/inventories/nothing/operational-carbon",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_operational_carbon: an unknown parameter",
   "path": "/api/v1/carbon/inventories/42ee97e7-10c3-5fdb-ae50-892cc63b7f01/operational-carbon?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope1: row 0",
   "path": "/api/v1/carbon/inventories/0c6de8f5-1c20-54c0-9a09-b55dd8d78ef4/scope1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope1: row 1",
   "path": "/api/v1/carbon/inventories/22014013-e5de-5993-9b98-6009a54ee2da/scope1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope1: row 2",
   "path": "/api/v1/carbon/inventories/4baf48b2-84bb-5ea8-aaca-b371de540922/scope1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope1: row 3",
   "path": "/api/v1/carbon/inventories/81ff6b73-9fa3-5902-abe5-c11b45b29467/scope1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope1: row 4",
   "path": "/api/v1/carbon/inventories/8830becd-8a28-5749-922a-b746818dfacc/scope1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope1: an unknown id",
   "path": "/api/v1/carbon/inventories/cbbe0aeb-831a-55df-a020-e6e27d788e1c/scope1",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_scope1: no id",
   "path": "/api/v1/carbon/inventories/nothing/scope1",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_scope1: an unknown parameter",
   "path": "/api/v1/carbon/inventories/0c6de8f5-1c20-54c0-9a09-b55dd8d78ef4/scope1?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope2: row 0",
   "path": "/api/v1/carbon/inventories/472ddfcf-fcc5-55f1-9d1b-6345ae999a0c/scope2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope2: row 1",
   "path": "/api/v1/carbon/inventories/415caee8-1b72-5e22-834f-67d3067e84b3/scope2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope2: row 2",
   "path": "/api/v1/carbon/inventories/a2f6ee6c-fcd4-5974-8991-275ffb85ff9b/scope2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope2: row 3",
   "path": "/api/v1/carbon/inventories/52b42307-634a-5f26-ba76-543ccc1681a7/scope2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope2: row 4",
   "path": "/api/v1/carbon/inventories/969d41c2-c5bd-5052-b44f-d0c61591afb5/scope2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope2: an unknown id",
   "path": "/api/v1/carbon/inventories/3a18134b-15c4-5f84-ba0a-6f03dc5dd3be/scope2",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_scope2: no id",
   "path": "/api/v1/carbon/inventories/nothing/scope2",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_scope2: an unknown parameter",
   "path": "/api/v1/carbon/inventories/472ddfcf-fcc5-55f1-9d1b-6345ae999a0c/scope2?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope3: row 0",
   "path": "/api/v1/carbon/inventories/28cfcdc4-c2d8-5d0d-bff3-10e7e5b10a56/scope3",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope3: row 1",
   "path": "/api/v1/carbon/inventories/aaafa107-23de-50d9-81a4-bc69b4577650/scope3",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope3: row 2",
   "path": "/api/v1/carbon/inventories/4d6625a1-5398-5ffc-9142-d2b80df2adef/scope3",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope3: row 3",
   "path": "/api/v1/carbon/inventories/0b331788-1754-5063-9cf9-76504c35f288/scope3",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope3: row 4",
   "path": "/api/v1/carbon/inventories/9f74f325-3421-522e-9be6-ddcf1f80d30f/scope3",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_scope3: an unknown id",
   "path": "/api/v1/carbon/inventories/796d06d6-c896-569f-94ec-1efb79d267f5/scope3",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "list_scope3: no id",
   "path": "/api/v1/carbon/inventories/nothing/scope3",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "list_scope3: an unknown parameter",
   "path": "/api/v1/carbon/inventories/28cfcdc4-c2d8-5d0d-bff3-10e7e5b10a56/scope3?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: all rows",
   "path": "/api/v1/carbon/material-factors",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: cost_item_id of a row",
   "path": "/api/v1/carbon/material-factors?cost_item_id=be0b73cb-101e-5b8b-8778-8a834d5aedf0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: cost_item_id of nothing",
   "path": "/api/v1/carbon/material-factors?cost_item_id=63ab4b91-1ad7-52ba-9404-6f813f1d9941",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: bad cost_item_id='nothing'",
   "path": "/api/v1/carbon/material-factors?cost_item_id=nothing",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad cost_item_id=''",
   "path": "/api/v1/carbon/material-factors?cost_item_id=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: region = '3ü regio'",
   "path": "/api/v1/carbon/material-factors?region=3%C3%BC%20regio",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: region = 'ü'",
   "path": "/api/v1/carbon/material-factors?region=%C3%BC",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: region = 'no such text'",
   "path": "/api/v1/carbon/material-factors?region=no%20such%20text",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: region = '%'",
   "path": "/api/v1/carbon/material-factors?region=%25",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: region = ''",
   "path": "/api/v1/carbon/material-factors?region=",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: offset = 0",
   "path": "/api/v1/carbon/material-factors?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: offset = 2",
   "path": "/api/v1/carbon/material-factors?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: offset = 1000",
   "path": "/api/v1/carbon/material-factors?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: bad offset='-1'",
   "path": "/api/v1/carbon/material-factors?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad offset='x'",
   "path": "/api/v1/carbon/material-factors?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad offset='1.5'",
   "path": "/api/v1/carbon/material-factors?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad offset=''",
   "path": "/api/v1/carbon/material-factors?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: limit = 1",
   "path": "/api/v1/carbon/material-factors?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: limit = 2",
   "path": "/api/v1/carbon/material-factors?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: limit = 500",
   "path": "/api/v1/carbon/material-factors?limit=500",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: bad limit='0'",
   "path": "/api/v1/carbon/material-factors?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad limit='501'",
   "path": "/api/v1/carbon/material-factors?limit=501",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad limit='x'",
   "path": "/api/v1/carbon/material-factors?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad limit='1.5'",
   "path": "/api/v1/carbon/material-factors?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: bad limit=''",
   "path": "/api/v1/carbon/material-factors?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_factors: second page of one",
   "path": "/api/v1/carbon/material-factors?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: behind the last page",
   "path": "/api/v1/carbon/material-factors?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_factors: an unknown parameter",
   "path": "/api/v1/carbon/material-factors?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_factor: row 0",
   "path": "/api/v1/carbon/material-factors/cff5a975-04e6-5068-bfae-70c8d811ea8d",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_factor: row 1",
   "path": "/api/v1/carbon/material-factors/f5c48d8e-5e86-5ef0-9fc3-414e0719aa17",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_factor: row 2",
   "path": "/api/v1/carbon/material-factors/2ae1d4e8-786e-53d8-a53b-4b8a9e3f3885",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_factor: row 3",
   "path": "/api/v1/carbon/material-factors/9b7fd5e5-a944-594c-99e6-d90bdddf65df",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_factor: row 4",
   "path": "/api/v1/carbon/material-factors/374a443a-9b23-57e1-866b-a48281749af9",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "get_factor: an unknown id",
   "path": "/api/v1/carbon/material-factors/d10a2cac-4dbc-5301-ba60-54de95ed4042",
   "expect": 404,
   "by": "python"
  },
  {
   "name": "get_factor: no id",
   "path": "/api/v1/carbon/material-factors/nothing",
   "expect": 400,
   "by": "python"
  },
  {
   "name": "get_factor: an unknown parameter",
   "path": "/api/v1/carbon/material-factors/cff5a975-04e6-5068-bfae-70c8d811ea8d?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: all rows",
   "path": "/api/v1/carbon/company/reports",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: offset = 0",
   "path": "/api/v1/carbon/company/reports?offset=0",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: offset = 2",
   "path": "/api/v1/carbon/company/reports?offset=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: offset = 1000",
   "path": "/api/v1/carbon/company/reports?offset=1000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: bad offset='-1'",
   "path": "/api/v1/carbon/company/reports?offset=-1",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad offset='x'",
   "path": "/api/v1/carbon/company/reports?offset=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad offset='1.5'",
   "path": "/api/v1/carbon/company/reports?offset=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad offset=''",
   "path": "/api/v1/carbon/company/reports?offset=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: limit = 1",
   "path": "/api/v1/carbon/company/reports?limit=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: limit = 2",
   "path": "/api/v1/carbon/company/reports?limit=2",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: limit = 100",
   "path": "/api/v1/carbon/company/reports?limit=100",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: bad limit='0'",
   "path": "/api/v1/carbon/company/reports?limit=0",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit='101'",
   "path": "/api/v1/carbon/company/reports?limit=101",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit='x'",
   "path": "/api/v1/carbon/company/reports?limit=x",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit='1.5'",
   "path": "/api/v1/carbon/company/reports?limit=1.5",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: bad limit=''",
   "path": "/api/v1/carbon/company/reports?limit=",
   "expect": 422,
   "by": "python"
  },
  {
   "name": "list_reports: second page of one",
   "path": "/api/v1/carbon/company/reports?limit=1&offset=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: behind the last page",
   "path": "/api/v1/carbon/company/reports?offset=100000",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_reports: an unknown parameter",
   "path": "/api/v1/carbon/company/reports?no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_targets: all rows",
   "path": "/api/v1/carbon/targets?project_id={shared}",
   "expect": 200,
   "by": "rust"
  },
  {
   "name": "list_targets: an unknown parameter",
   "path": "/api/v1/carbon/targets?project_id={shared}&no_such_parameter=1",
   "expect": 200,
   "by": "rust"
  }
 ]
}
""")
