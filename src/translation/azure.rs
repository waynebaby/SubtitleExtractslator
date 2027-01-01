//! Azure RBAC uses the Azure Identity SDK, never a .NET runtime.
use anyhow::{Context, Result};
use azure_core::credentials::{Secret, TokenCredential};
use azure_identity::{
    ClientCertificateCredential, ClientCertificateCredentialOptions, ClientSecretCredential,
    DeveloperToolsCredential, ManagedIdentityCredential, ManagedIdentityCredentialOptions,
    UserAssignedId, WorkloadIdentityCredential,
};
// The vendored feature also links the Azure SDK certificate provider on every RID.
use openssl::{pkcs12::Pkcs12, pkey::PKey, stack::Stack, x509::X509};
use std::{
    env,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::runtime::{Builder, Runtime};

pub struct Azure {
    runtime: Runtime,
    scope: String,
    credential: Mutex<Option<Arc<dyn TokenCredential>>>,
}

impl Azure {
    pub fn new() -> Result<Self> {
        Ok(Self {
            runtime: Builder::new_current_thread().enable_all().build()?,
            scope: env::var("LLM_AZURE_SCOPE")
                .unwrap_or_else(|_| "https://cognitiveservices.azure.com/.default".into()),
            credential: Mutex::default(),
        })
    }

    pub fn token(&self) -> Result<Secret> {
        let mut cached = self.credential.lock().unwrap();
        let scopes = [self.scope.as_str()];
        self.runtime.block_on(async {
            if let Some(cred) = cached.as_ref() {
                return Ok(cred.get_token(&scopes, None).await?.token);
            }
            let tenant = env::var("AZURE_TENANT_ID").ok();
            let client = env::var("AZURE_CLIENT_ID").ok();
            let selected: Arc<dyn TokenCredential> =
                if let (Some(tenant), Some(client), Ok(secret)) =
                    (&tenant, &client, env::var("AZURE_CLIENT_SECRET"))
                {
                    ClientSecretCredential::new(tenant, client.clone(), Secret::new(secret), None)?
                } else if let (Some(tenant), Some(client), Some(path)) = (
                    &tenant,
                    &client,
                    env::var_os("AZURE_CLIENT_CERTIFICATE_PATH"),
                ) {
                    let options = ClientCertificateCredentialOptions {
                        password: env::var("AZURE_CLIENT_CERTIFICATE_PASSWORD")
                            .ok()
                            .map(Secret::new),
                        ..Default::default()
                    };
                    let certificate =
                        std::fs::read(path).context("Cannot read Azure client certificate.")?;
                    ClientCertificateCredential::new(
                        tenant.clone(),
                        client.clone(),
                        certificate_bytes(certificate, options.password.as_ref())?.into(),
                        Some(options),
                    )?
                } else if env::var_os("AZURE_FEDERATED_TOKEN_FILE").is_some() {
                    WorkloadIdentityCredential::new(None)?
                } else {
                    let options = ManagedIdentityCredentialOptions {
                        user_assigned_id: client.map(UserAssignedId::ClientId),
                        ..Default::default()
                    };
                    if let Ok(identity) = ManagedIdentityCredential::new(Some(options)) {
                        // Limit the IMDS probe on machines with no managed identity.
                        let timeout = if env::var_os("IDENTITY_ENDPOINT").is_some() {
                            15
                        } else {
                            2
                        };
                        if let Ok(Ok(token)) = tokio::time::timeout(
                            Duration::from_secs(timeout),
                            identity.get_token(&scopes, None),
                        )
                        .await
                        {
                            *cached = Some(identity);
                            return Ok(token.token);
                        }
                    }
                    DeveloperToolsCredential::new(None)?
                };
            let token = selected
                .get_token(&scopes, None)
                .await
                .context("Failed to obtain Azure access token.")?;
            *cached = Some(selected);
            Ok(token.token)
        })
    }
}

// Azure.Identity accepts combined PEM files. The Rust SDK requires PKCS12.
// Normalize only the container in memory and leave authentication to the SDK.
fn certificate_bytes(data: Vec<u8>, password: Option<&Secret>) -> Result<Vec<u8>> {
    if !data.trim_ascii_start().starts_with(b"-----BEGIN ") {
        return Ok(data);
    }
    let password = password.map(Secret::secret).unwrap_or_default();
    let key = PKey::private_key_from_pem_passphrase(&data, password.as_bytes())?;
    let mut certs = X509::stack_from_pem(&data)?.into_iter();
    let leaf = certs
        .next()
        .context("No Azure client certificate in PEM.")?;
    let mut bundle = Pkcs12::builder();
    bundle.pkey(&key).cert(&leaf);
    if !certs.as_slice().is_empty() {
        let mut chain = Stack::new()?;
        for cert in certs {
            chain.push(cert)?;
        }
        bundle.ca(chain);
    }
    Ok(bundle.build2(password)?.to_der()?)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pfx_passes_through_for_sdk_validation() {
        let data = vec![48, 130, 1, 2, 3];
        assert_eq!(certificate_bytes(data.clone(), None).unwrap(), data);
    }

    #[test]
    fn malformed_pem_does_not_prompt_or_expose_fixture() {
        let data = b"-----BEGIN CERTIFICATE-----\ntest-only\n-----END CERTIFICATE-----\n";
        let error = certificate_bytes(data.to_vec(), None).unwrap_err();
        assert!(!error.to_string().contains("test-only"));
    }
}
