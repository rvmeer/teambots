// Standalone, opt-in gateway VM. Provisioning only: see docs/operations/organisatie-instances.md.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param namePrefix string = 'teambots-gateway'
param dnsLabel string
@description('Own public DNS hostname; create its A record pointing at the publicIp output.')
param domain string
param instanceId string = 'gateway'
param vmSize string = 'Standard_B2ms'
param adminUsername string = 'azureuser'
param sshPublicKey string
@description('Existing ACR, Key Vault and Application Insights resource names in this resource group.')
param acrName string
param keyVaultName string
param appInsightsName string
@description('Reference only; provision the private signing key separately, never in Bicep parameters.')
param signingSecretName string = 'teambots-gateway-signing-key'
@description('Container path to the read-only, operator-managed fleet register with OIDC client/secret references.')
param fleetFile string = '/etc/teambots/fleet.yaml'
@description('Gateway primary-login providers: slug => {issuer, client_id, client_secret: secret reference name, label}. No secret values.')
param oidcProviders object

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = { name: acrName }
resource kv 'Microsoft.KeyVault/vaults@2023-07-01' existing = { name: keyVaultName }
resource insights 'Microsoft.Insights/components@2020-02-02' existing = { name: appInsightsName }

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${namePrefix}-nsg'
  location: location
  properties: {
    securityRules: [
      for port in [80, 443]: {
        name: 'https-acme-${port}'
        properties: {
          priority: port == 80 ? 100 : 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: 'Internet'
          sourcePortRange: '*'
          destinationAddressPrefix: '*'
          destinationPortRange: string(port)
        }
      }
    ]
  }
}
resource network 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${namePrefix}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.61.0.0/16'] }
    subnets: [
      { name: 'gateway', properties: { addressPrefix: '10.61.1.0/24', networkSecurityGroup: { id: nsg.id } } }
    ]
  }
}
resource ip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${namePrefix}-ip'
  location: location
  sku: { name: 'Standard' }
  properties: {
    publicIPAllocationMethod: 'Static'
    dnsSettings: { domainNameLabel: dnsLabel }
  }
}
resource nic 'Microsoft.Network/networkInterfaces@2024-05-01' = {
  name: '${namePrefix}-nic'
  location: location
  properties: {
    ipConfigurations: [
      {
        name: 'gateway'
        properties: {
          subnet: { id: network.properties.subnets[0].id }
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: { id: ip.id }
        }
      }
    ]
  }
}
resource vm 'Microsoft.Compute/virtualMachines@2024-07-01' = {
  name: '${namePrefix}-vm'
  location: location
  identity: { type: 'SystemAssigned' }
  properties: {
    hardwareProfile: { vmSize: vmSize }
    storageProfile: {
      imageReference: { publisher: 'Canonical', offer: 'ubuntu-24_04-lts', sku: 'server', version: 'latest' }
      osDisk: { createOption: 'FromImage', diskSizeGB: 32, deleteOption: 'Detach', managedDisk: { storageAccountType: 'Premium_LRS' } }
      dataDisks: [
        { name: '${namePrefix}-data', lun: 0, createOption: 'Empty', diskSizeGB: 32, deleteOption: 'Detach', managedDisk: { storageAccountType: 'Premium_LRS' } }
      ]
    }
    osProfile: {
      computerName: 'tb-gateway'
      adminUsername: adminUsername
      customData: base64(loadTextContent('../scripts/cloud-init.yaml'))
      linuxConfiguration: {
        disablePasswordAuthentication: true
        ssh: { publicKeys: [{ path: '/home/${adminUsername}/.ssh/authorized_keys', keyData: sshPublicKey }] }
      }
    }
    networkProfile: { networkInterfaces: [{ id: nic.id }] }
    diagnosticsProfile: { bootDiagnostics: { enabled: true } }
  }
}
resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(acr.id, vm.id, 'AcrPull')
  scope: acr
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
  }
}
resource secrets 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(kv.id, vm.id, 'KeyVaultSecretsUser')
  scope: kv
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-b874-0445c86b69e6')
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
  }
}
resource telemetry 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(insights.id, vm.id, 'MonitoringMetricsPublisher')
  scope: insights
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '3913510d-42f4-4e42-8a64-420c390055eb')
    principalId: vm.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output publicIp string = ip.properties.ipAddress
output azureHostname string = ip.properties.dnsSettings.fqdn
output vmName string = vm.name
output signingKeyReference object = { vaultUrl: kv.properties.vaultUri, secretName: signingSecretName }
output gatewayEnvironment object = {
  TEAMBOTS_MODE: 'gateway'
  TEAMBOTS_INSTANCE: instanceId
  TB_INSTANCE_ID: instanceId
  TB_PUBLIC_URL: 'https://${domain}'
  PUBLIC_BASE_URL: 'https://${domain}'
  TB_FLEET_FILE: fleetFile
  TB_OIDC_PROVIDERS: string(oidcProviders)
  TB_KEYVAULT_URL: kv.properties.vaultUri
  APPLICATIONINSIGHTS_CONNECTION_STRING: insights.properties.ConnectionString
}
