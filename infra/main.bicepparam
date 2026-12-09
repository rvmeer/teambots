using 'main.bicep'

param location = 'westeurope'
param dnsLabel = 'teambots-ict'
param vmSize = 'Standard_D4as_v5'
// sshPublicKey and deployerObjectId are passed by scripts/deploy.sh
param sshPublicKey = ''
param deployerObjectId = ''
