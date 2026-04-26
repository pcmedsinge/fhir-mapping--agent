// Azure Container Apps deployment for fhir-mapping-agent
//
// What this provisions (all in one resource group):
//   - Container Apps Environment (consumption plan, scale-to-zero)
//   - Container App: fhir-mapping-agent  (the FastAPI service)
//   - Azure Container Registry (to host the Docker image)
//
// Deliberately minimal — no VNet, no Postgres (add in a later phase when
// you need persistent job storage). The app uses the in-memory job store.
//
// Deploy via GitHub Actions (see .github/workflows/deploy.yml) or manually:
//
//   az login
//   az group create -n fhir-mapping-agent-rg -l eastus
//   az deployment group create \
//     --resource-group fhir-mapping-agent-rg \
//     --template-file infra/main.bicep \
//     --parameters @infra/parameters.json

@description('Azure region for all resources')
param location string = resourceGroup().location

@description('Short environment label: dev | staging | prod')
@allowed(['dev', 'staging', 'prod'])
param env string = 'dev'

@description('Docker image tag to deploy (e.g. sha-abc1234)')
param imageTag string = 'latest'

@description('API key for the /map endpoint. Leave empty to disable auth.')
@secure()
param apiKey string = ''

@description('OpenAI API key for the agent.')
@secure()
param openaiApiKey string = ''

@description('Langfuse public key (optional — observability disabled when empty).')
param langfusePublicKey string = ''

@description('Langfuse secret key (optional).')
@secure()
param langfuseSecretKey string = ''

// ---------------------------------------------------------------------------
// Naming
// ---------------------------------------------------------------------------
var prefix = 'fhirmap'
var suffix = env
var acrName = '${prefix}acr${suffix}'  // must be globally unique, alphanumeric
var envName = '${prefix}-env-${suffix}'
var appName = '${prefix}-api-${suffix}'
var imageName = '${acrName}.azurecr.io/fhir-mapping-agent:${imageTag}'

// ---------------------------------------------------------------------------
// Azure Container Registry
// ---------------------------------------------------------------------------
resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: acrName
  location: location
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: true  // needed for Container Apps managed identity pull
  }
}

// ---------------------------------------------------------------------------
// Container Apps Environment (consumption plan — scale-to-zero)
// ---------------------------------------------------------------------------
resource caEnv 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'azure-monitor'
    }
  }
}

// ---------------------------------------------------------------------------
// Container App
// ---------------------------------------------------------------------------
resource caApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: appName
  location: location
  properties: {
    environmentId: caEnv.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8000
        transport: 'http'
        // Only allow HTTPS — Azure terminates TLS at the ingress.
        allowInsecure: false
      }
      // Pull from ACR using admin credentials (simple for a solo project;
      // switch to managed identity for a team deployment).
      registries: [
        {
          server: acr.properties.loginServer
          username: acr.listCredentials().username
          passwordSecretRef: 'acr-password'
        }
      ]
      secrets: [
        {
          name: 'acr-password'
          value: acr.listCredentials().passwords[0].value
        }
        {
          name: 'api-key'
          value: apiKey
        }
        {
          name: 'openai-api-key'
          value: openaiApiKey
        }
        {
          name: 'langfuse-secret-key'
          value: langfuseSecretKey
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: imageName
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            { name: 'APP_ENV', value: env }
            { name: 'API_KEY', secretRef: 'api-key' }
            { name: 'OPENAI_API_KEY', secretRef: 'openai-api-key' }
            { name: 'LANGFUSE_PUBLIC_KEY', value: langfusePublicKey }
            { name: 'LANGFUSE_SECRET_KEY', secretRef: 'langfuse-secret-key' }
            { name: 'RATE_LIMIT_RPM', value: '60' }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 10
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              initialDelaySeconds: 5
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0  // scale-to-zero when idle
        maxReplicas: 3
        rules: [
          {
            name: 'http-scaling'
            http: {
              metadata: {
                concurrentRequests: '10'
              }
            }
          }
        ]
      }
    }
  }
}

// ---------------------------------------------------------------------------
// Outputs
// ---------------------------------------------------------------------------
output acrLoginServer string = acr.properties.loginServer
output appUrl string = 'https://${caApp.properties.configuration.ingress.fqdn}'
output appName string = caApp.name
