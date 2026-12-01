// Deploy separately into the resource group of the shared Log Analytics workspace.
targetScope = 'resourceGroup'
param location string = resourceGroup().location
param workspaceName string
param workbookName string = guid(resourceGroup().id, 'teambots-fleet-workbook')
resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = { name: workspaceName }
resource workbook 'Microsoft.Insights/workbooks@2023-06-01' = {
  name: workbookName
  location: location
  kind: 'shared'
  properties: {
    displayName: 'TeamBots — organisatie-instances'
    category: 'workbook'
    sourceId: workspace.id
    version: '1.0'
    serializedData: loadTextContent('fleet-workbook.json')
  }
}
output workbookId string = workbook.id
