mock_provider "azurerm" {}
mock_provider "azapi" {}

variables {
  resource_group_name  = "example-pulse"
  location             = "canadacentral"
  storage_account_name = "examplepulse123"
  function_app_name    = "example-pulse-api"
  static_web_app_name  = "example-pulse"
}

run "existing_flex_default" {
  command = plan
  assert {
    condition     = length(azurerm_function_app_flex_consumption.this) == 1 && length(azurerm_linux_function_app.dedicated) == 0
    error_message = "Existing callers must retain Flex hosting by default."
  }
  assert {
    condition     = azurerm_service_plan.this[0].sku_name == "FC1"
    error_message = "The existing Flex plan must remain FC1."
  }
  assert {
    condition     = azurerm_static_web_app.this.resource_group_name == var.resource_group_name
    error_message = "Existing callers must retain the shared product resource group."
  }
  assert {
    condition     = azurerm_function_app_flex_consumption.this[0].app_settings.AzureWebJobsStorage == "" && azurerm_function_app_flex_consumption.this[0].app_settings.AzureWebJobsStorage__accountName == azurerm_storage_account.this.name
    error_message = "Flex must keep its explicit identity-based host storage settings."
  }
}

run "fixed_capacity_preserves_security_and_timers" {
  command = plan
  variables {
    hosting_mode  = "dedicated"
    dedicated_sku = "B2"
  }
  assert {
    condition     = length(azurerm_function_app_flex_consumption.this) == 0 && length(azurerm_linux_function_app.dedicated) == 1
    error_message = "Dedicated hosting must select only the Linux Function App."
  }
  assert {
    condition     = azurerm_service_plan.dedicated[0].sku_name == "B2" && azurerm_service_plan.dedicated[0].worker_count == 1 && azurerm_linux_function_app.dedicated[0].site_config[0].always_on
    error_message = "Fixed hosting must use one B2 worker with Always On for HTTP and timers."
  }
  assert {
    condition     = azurerm_linux_function_app.dedicated[0].client_certificate_enabled && azurerm_linux_function_app.dedicated[0].client_certificate_mode == "Required" && azurerm_linux_function_app.dedicated[0].client_certificate_exclusion_paths == join(";", var.browser_paths)
    error_message = "Device TLS certificate requirements and browser exclusions must be preserved."
  }
  assert {
    condition     = azurerm_linux_function_app.dedicated[0].storage_uses_managed_identity && !azurerm_storage_account.this.shared_access_key_enabled && !azurerm_linux_function_app.dedicated[0].webdeploy_publish_basic_authentication_enabled
    error_message = "Dedicated hosting must retain identity-based storage and disabled publish credentials."
  }
  assert {
    condition     = !contains(keys(azurerm_linux_function_app.dedicated[0].app_settings), "AzureWebJobsStorage") && !contains(keys(azurerm_linux_function_app.dedicated[0].app_settings), "AzureWebJobsStorage__accountName")
    error_message = "The dedicated provider must own host storage settings without duplicate app_settings entries."
  }
  assert {
    condition     = azapi_update_resource.auth_exclusions.body.properties.globalValidation.requireAuthentication && azapi_update_resource.auth_exclusions.body.properties.globalValidation.excludedPaths == var.unauthenticated_paths
    error_message = "Linked browser authentication must remain required outside agent paths."
  }
}

run "reject_unsupported_hosting_mode" {
  command = plan
  variables {
    hosting_mode = "unknown"
  }
  expect_failures = [var.hosting_mode]
}

run "user_assigned_identity_flex" {
  command = plan
  variables {
    user_assigned_identity = {
      id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ids/providers/Microsoft.ManagedIdentity/userAssignedIdentities/example"
      client_id    = "11111111-1111-1111-1111-111111111111"
      principal_id = "22222222-2222-2222-2222-222222222222"
    }
  }
  assert {
    condition     = azurerm_function_app_flex_consumption.this[0].identity[0].type == "UserAssigned" && azurerm_function_app_flex_consumption.this[0].storage_authentication_type == "UserAssignedIdentity"
    error_message = "Flex must run on the user-assigned identity, storage included."
  }
  assert {
    condition     = azurerm_function_app_flex_consumption.this[0].app_settings.AZURE_CLIENT_ID == "11111111-1111-1111-1111-111111111111" && azurerm_function_app_flex_consumption.this[0].app_settings.AzureWebJobsStorage__clientId == "11111111-1111-1111-1111-111111111111"
    error_message = "The code and the host must select the user-assigned identity by client id."
  }
  assert {
    condition     = azurerm_role_assignment.tables.principal_id == "22222222-2222-2222-2222-222222222222" && length(azapi_update_resource.flex_key_vault_reference_identity) == 1
    error_message = "Grants and Key Vault references must use the user-assigned identity."
  }
}

run "user_assigned_identity_dedicated" {
  command = plan
  variables {
    hosting_mode = "dedicated"
    user_assigned_identity = {
      id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ids/providers/Microsoft.ManagedIdentity/userAssignedIdentities/example"
      client_id    = "11111111-1111-1111-1111-111111111111"
      principal_id = "22222222-2222-2222-2222-222222222222"
    }
  }
  assert {
    condition     = azurerm_linux_function_app.dedicated[0].identity[0].type == "UserAssigned" && azurerm_linux_function_app.dedicated[0].key_vault_reference_identity_id != null
    error_message = "Dedicated hosting must run on the user-assigned identity, Key Vault references included."
  }
}


run "static_web_app_uses_separate_group" {
  command = plan

  variables {
    static_web_app_resource_group_name = "example-web"
    custom_domain                      = "product.example.com"
    dns_zone_name                      = "example.com"
  }

  assert {
    condition     = azurerm_static_web_app.this.resource_group_name == "example-web"
    error_message = "The Static Web App must use its own resource group."
  }

  assert {
    condition = alltrue([
      azurerm_storage_account.this.resource_group_name == var.resource_group_name,
      azurerm_service_plan.this[0].resource_group_name == var.resource_group_name,
      azurerm_function_app_flex_consumption.this[0].resource_group_name == var.resource_group_name,
      azurerm_dns_cname_record.this[0].resource_group_name == var.resource_group_name
    ])
    error_message = "The group override must leave storage, the Function App, and DNS in the product group."
  }
}

run "reader_identity_keeps_primary_storage_and_host_identity" {
  command = plan
  variables {
    user_assigned_identity = {
      id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ids/providers/Microsoft.ManagedIdentity/userAssignedIdentities/primary"
      client_id    = "11111111-1111-1111-1111-111111111111"
      principal_id = "22222222-2222-2222-2222-222222222222"
    }
    additional_user_assigned_identity_ids = ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ids/providers/Microsoft.ManagedIdentity/userAssignedIdentities/reader"]
  }
  assert {
    condition = (
      length(azurerm_function_app_flex_consumption.this[0].identity[0].identity_ids) == 2 &&
      azurerm_function_app_flex_consumption.this[0].app_settings.AZURE_CLIENT_ID == "11111111-1111-1111-1111-111111111111" &&
      azurerm_function_app_flex_consumption.this[0].storage_user_assigned_identity_id == var.user_assigned_identity.id &&
      azurerm_role_assignment.tables.principal_id == "22222222-2222-2222-2222-222222222222" &&
      azurerm_role_assignment.blobs.principal_id == "22222222-2222-2222-2222-222222222222"
    )
    error_message = "Attaching a reader must not move storage, host selection or module grants to it."
  }
}

run "extra_identity_preserves_the_system_assigned_principal" {
  command = plan
  variables {
    hosting_mode = "dedicated"
    additional_user_assigned_identity_ids = ["/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/ids/providers/Microsoft.ManagedIdentity/userAssignedIdentities/reader"]
  }
  assert {
    condition     = azurerm_linux_function_app.dedicated[0].identity[0].type == "SystemAssigned, UserAssigned" && !contains(keys(local.app_settings), "AZURE_CLIENT_ID")
    error_message = "An additional reader must retain system-assigned host/storage identity for existing callers."
  }
}
