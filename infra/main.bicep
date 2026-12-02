// TeamBots on one VM in rg-teambots. See docs/superpowers/specs/2026-11-20-teambots-azure-design.md.
targetScope = 'resourceGroup'

param location string = 'westeurope'
param dnsLabel string = 'teambots-ict'
param vmSize string = 'Standard_D4as_v5'
param adminUsername string = 'azureuser'
@description('SSH public key for the admin user (SSH is closed in the NSG; open it temporarily when needed).')
param sshPublicKey string
@description('Object id of the person deploying; gets Key Vault Secrets Officer to set the secrets.')
param deployerObjectId string
param foundryResourceGroup string = 'tandi-openai-rg'
param foundryAccountName string = 'tandi-openai'
@description('Days Log Analytics keeps the app\'s logs, traces and metrics.')
param logRetentionDays int = 30
@description('Daily ingestion cap of the Log Analytics workspace in GB; ingestion stops for the day when reached.')
param logDailyCapGb int = 1
@description('Stop (deallocate) the VM every evening and start it on weekday mornings, to save costs outside office hours.')
param officeHoursEnabled bool = true
@description('Time the VM is stopped every day (HHmm, W. Europe time).')
param autoShutdownTime string = '1800'
@description('Hour the VM is started on weekdays (W. Europe time); it stays off in the weekend.')
param autoStartHour int = 9

var suffix = take(uniqueString(resourceGroup().id), 8)
var vmName = 'vm-teambots'
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  acrTasksContributor: 'fb382eab-e894-4461-af04-94435c366c3f'
  kvSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  kvSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7'
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  vmContributor: '9980e02c-c2be-4d73-94e8-173b1dc7cf3c'
}

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: 'nsg-teambots'
  location: location
  properties: {
    securityRules: [
      {
        name: 'allow-https'
        properties: { priority: 100, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'Internet', sourcePortRange: '*', destinationAddressPrefix: '*', destinationPortRange: '443' }
      }
      {
        name: 'allow-http-acme'
        properties: { priority: 110, direction: 'Inbound', access: 'Allow', protocol: 'Tcp', sourceAddressPrefix: 'Internet', sourcePortRange: '*', destinationAddressPrefix: '*', destinationPortRange: '80' }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-teambots'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.60.0.0/16'] }
    subnets: [
      { name: 'snet-vm', properties: { addressPrefix: '10.60.1.0/24', networkSecurityGroup: { id: nsg.id } } }
    ]
  }
}

resource pip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-teambots'
  location: location
  sku: { name: 'Standard' }
  properties: {
    publicIPAllocationMethod: 'Static'
    dnsSettings: { domainNameLabel: dnsLabel }
  }
}

resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: 'nic-teambots'
  location: location
  properties: {
    ipConfigurations: [
      {
        name: 'ipconfig1'
        properties: {
          subnet: { id: vnet.properties.subnets[0].id }
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: { id: pip.id }
        }
      }
    ]
  }
}

resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: vmName
  location: location
  identity: { type: 'SystemAssigned' }
  properties: {
    hardwareProfile: { vmSize: vmSize }
    storageProfile: {
      imageReference: { publisher: 'Canonical', offer: 'ubuntu-24_04-lts', sku: 'server', version: 'latest' }
      osDisk: { name: 'osdisk-teambots', createOption: 'FromImage', diskSizeGB: 64, managedDisk: { storageAccountType: 'Premium_LRS' }, deleteOption: 'Detach' }
      dataDisks: [
        { name: 'datadisk-teambots', lun: 0, createOption: 'Empty', diskSizeGB: 128, managedDisk: { storageAccountType: 'Premium_LRS' }, deleteOption: 'Detach' }
      ]
    }
    osProfile: {
      computerName: vmName
      adminUsername: adminUsername
      customData: base64(loadTextContent('../scripts/cloud-init.yaml'))
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: { publicKeys: [ { path: '/home/${adminUsername}/.ssh/authorized_keys', keyData: sshPublicKey } ] }
        patchSettings: { patchMode: 'ImageDefault', assessmentMode: 'AutomaticByPlatform' }
      }
    }
    networkProfile: { networkInterfaces: [ { id: nic.id } ] }
    diagnosticsProfile: { bootDiagnostics: { enabled: true } }
  }
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acrteambots${suffix}'
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-teambots-${suffix}'
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 90
    enablePurgeProtection: true
  }
}

resource vmAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, vm.id, roles.acrPull)
  scope: acr
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull), principalId: vm.identity.principalId, principalType: 'ServicePrincipal' }
}

// The app builds project computers from a repo's devcontainer.json with ACR Tasks (app/devcontainer.py, decision 033)
resource vmAcrTasks 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, vm.id, roles.acrTasksContributor)
  scope: acr
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrTasksContributor), principalId: vm.identity.principalId, principalType: 'ServicePrincipal' }
}

resource vmKvSecrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, vm.id, roles.kvSecretsUser)
  scope: kv
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsUser), principalId: vm.identity.principalId, principalType: 'ServicePrincipal' }
}

resource deployerKv 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, deployerObjectId, roles.kvSecretsOfficer)
  scope: kv
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsOfficer), principalId: deployerObjectId, principalType: 'User' }
}

// Office hours: Azure's auto-shutdown deallocates the VM in the evening (no compute costs at night), a Logic App
// starts it again on weekday mornings with its own managed identity, so it stays off in the weekend. W. Europe time follows daylight saving time.
resource autoShutdown 'Microsoft.DevTestLab/schedules@2018-09-15' = {
  name: 'shutdown-computevm-${vmName}'
  location: location
  properties: {
    status: officeHoursEnabled ? 'Enabled' : 'Disabled'
    taskType: 'ComputeVmShutdownTask'
    dailyRecurrence: { time: autoShutdownTime }
    timeZoneId: 'W. Europe Standard Time'
    targetResourceId: vm.id
    notificationSettings: { status: 'Disabled' }
  }
}

resource autoStart 'Microsoft.Logic/workflows@2019-05-01' = {
  name: 'logic-teambots-start'
  location: location
  identity: { type: 'SystemAssigned' }
  properties: {
    state: officeHoursEnabled ? 'Enabled' : 'Disabled'
    definition: {
      '$schema': 'https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#'
      contentVersion: '1.0.0.0'
      triggers: {
        weekdays: {
          type: 'Recurrence'
          recurrence: {
            frequency: 'Week'
            interval: 1
            timeZone: 'W. Europe Standard Time'
            schedule: { weekDays: [ 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday' ], hours: [ autoStartHour ], minutes: [ 0 ] }
          }
        }
      }
      actions: {
        startVm: {
          type: 'Http'
          inputs: {
            method: 'POST'
            uri: '${environment().resourceManager}${substring(vm.id, 1)}/start?api-version=2024-07-01'
            authentication: { type: 'ManagedServiceIdentity', audience: environment().resourceManager }
          }
        }
      }
    }
  }
}

resource autoStartVm 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vm.id, autoStart.id, roles.vmContributor)
  scope: vm
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.vmContributor), principalId: autoStart.identity.principalId, principalType: 'ServicePrincipal' }
}

module foundryRoles 'foundry-roles.bicep' = {
  name: 'teambots-foundry-roles'
  scope: resourceGroup(foundryResourceGroup)
  params: { accountName: foundryAccountName, principalId: vm.identity.principalId }
}

// Observability: the app sends traces, logs and metrics with OpenTelemetry (app/telemetry.py) to Application
// Insights, stored in this Log Analytics workspace. Only Entra auth (the VM's managed identity), no ingestion key.
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-teambots'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: logRetentionDays
    workspaceCapping: { dailyQuotaGb: logDailyCapGb }
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-teambots'
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logs.id
    IngestionMode: 'LogAnalytics'
    DisableLocalAuth: true
  }
}

resource vmTelemetry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appInsights.id, vm.id, roles.monitoringMetricsPublisher)
  scope: appInsights
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.monitoringMetricsPublisher), principalId: vm.identity.principalId, principalType: 'ServicePrincipal' }
}

// Daily backup of the VM, kept 7 days.
resource vault 'Microsoft.RecoveryServices/vaults@2024-04-01' = {
  name: 'rsv-teambots'
  location: location
  sku: { name: 'RS0', tier: 'Standard' }
  properties: { publicNetworkAccess: 'Enabled' }
}

resource backupPolicy 'Microsoft.RecoveryServices/vaults/backupPolicies@2024-04-01' = {
  parent: vault
  name: 'daily-7d'
  properties: {
    backupManagementType: 'AzureIaasVM'
    instantRpRetentionRangeInDays: 2
    timeZone: 'W. Europe Standard Time'
    schedulePolicy: { schedulePolicyType: 'SimpleSchedulePolicy', scheduleRunFrequency: 'Daily', scheduleRunTimes: ['2026-01-01T02:00:00Z'] }
    retentionPolicy: {
      retentionPolicyType: 'LongTermRetentionPolicy'
      dailySchedule: { retentionTimes: ['2026-01-01T02:00:00Z'], retentionDuration: { count: 7, durationType: 'Days' } }
    }
  }
}

var containerName = 'iaasvmcontainer;iaasvmcontainerv2;${resourceGroup().name};${vmName}'
resource protectedVm 'Microsoft.RecoveryServices/vaults/backupFabrics/protectionContainers/protectedItems@2024-04-01' = {
  name: '${vault.name}/Azure/${containerName}/vm;iaasvmcontainerv2;${resourceGroup().name};${vmName}'
  properties: { protectedItemType: 'Microsoft.Compute/virtualMachines', policyId: backupPolicy.id, sourceResourceId: vm.id }
}

output fqdn string = pip.properties.dnsSettings.fqdn
output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output keyVaultName string = kv.name
output keyVaultUrl string = kv.properties.vaultUri
output vmName string = vm.name
// Not a secret: with DisableLocalAuth the key in it cannot ingest anything without an Entra token.
output appInsightsConnectionString string = appInsights.properties.ConnectionString
output foundryResourceId string = foundryRoles.outputs.accountId
