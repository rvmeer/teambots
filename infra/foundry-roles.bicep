// Roles for the VM's managed identity on the existing AI Foundry account (another resource group).
param accountName string
param principalId string

var openAiUser = '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
var reader = 'acdd72a7-3385-48ef-bd42-f606fba81ae7'
// Foundry User: Claude deployments are served at /anthropic/v1/*, which needs AIServices data actions.
var foundryUser = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

resource account 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = {
  name: accountName
}

resource chat 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, principalId, openAiUser)
  scope: account
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', openAiUser), principalId: principalId, principalType: 'ServicePrincipal' }
}

resource list 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, principalId, reader)
  scope: account
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', reader), principalId: principalId, principalType: 'ServicePrincipal' }
}

resource claude 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(account.id, principalId, foundryUser)
  scope: account
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', foundryUser), principalId: principalId, principalType: 'ServicePrincipal' }
}

output accountId string = account.id
