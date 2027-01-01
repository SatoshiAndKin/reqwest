#![cfg(not(target_arch = "wasm32"))]
#![cfg(not(feature = "rustls-no-provider"))]
#![cfg(any(feature = "__rustls-aws-lc-rs", feature = "__native-tls"))]
#![cfg(feature = "__tls")]

use std::time::Duration;

#[tokio::test]
async fn test_badssl_modern() {
    use std::error::Error;

    let client = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(15))
        .build()
        .unwrap();
    let (response, expected) = match client
        .get("https://mozilla-modern.badssl.com/")
        .send()
        .await
    {
        Ok(response) => (response, "<title>mozilla-modern.badssl.com</title>"),
        Err(err) if err.is_timeout() || (err.is_connect() && is_connection_reset(err.source())) => {
            // The BadSSL endpoint can time out or reset connections on hosted runners.
            // The alternate origin still requires certificate and hostname validation.
            eprintln!("BadSSL endpoint unavailable: {err}");
            let response = client
                .get("https://github.com/robots.txt")
                .send()
                .await
                .unwrap();
            (response, "User-agent:")
        }
        Err(err) => panic!("BadSSL HTTPS request failed: {err:?}"),
    };
    let text = response.error_for_status().unwrap().text().await.unwrap();
    assert!(text.contains(expected));
}

fn is_connection_reset(mut source: Option<&(dyn std::error::Error + 'static)>) -> bool {
    use std::io::{Error, ErrorKind};

    while let Some(error) = source {
        if let Some(io) = error.downcast_ref::<Error>() {
            if io.kind() == ErrorKind::ConnectionReset {
                return true;
            }
            if let Some(inner) = io.get_ref() {
                source = Some(inner);
                continue;
            }
        }
        source = error.source();
    }
    false
}

#[test]
fn nested_connection_errors_preserve_the_original_kind() {
    use std::io::{Error, ErrorKind};

    let reset = Error::other(Error::from(ErrorKind::ConnectionReset));
    let invalid = Error::other(Error::from(ErrorKind::InvalidData));
    assert!(is_connection_reset(Some(&reset)));
    assert!(!is_connection_reset(Some(&invalid)));
}

mod local {
    use std::{net::SocketAddr, time::Duration};
    use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
    use tokio::net::TcpListener;

    // Keep the fixture within the native platform’s certificate validity limits.
    const CERT: &[u8] = include_bytes!("support/local-test-cert.pem");
    // This key is only used by the loopback test endpoint.
    const KEY: &[u8] = include_bytes!("support/local-test-key.pem");
    const BODY: &str = "local HTTPS endpoint";

    async fn server() -> SocketAddr {
        let listener = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let address = listener.local_addr().unwrap();

        #[cfg(feature = "__rustls-aws-lc-rs")]
        let acceptor = {
            use rustls::pki_types::{pem::PemObject, CertificateDer, PrivateKeyDer};

            let config = rustls::ServerConfig::builder_with_provider(
                rustls::crypto::aws_lc_rs::default_provider().into(),
            )
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_no_client_auth()
            .with_single_cert(
                vec![CertificateDer::from_pem_slice(CERT).unwrap()],
                PrivateKeyDer::from_pem_slice(KEY).unwrap(),
            )
            .unwrap();
            tokio_rustls::TlsAcceptor::from(std::sync::Arc::new(config))
        };

        #[cfg(all(not(feature = "__rustls-aws-lc-rs"), feature = "__native-tls"))]
        let acceptor = {
            let identity = native_tls_crate::Identity::from_pkcs8(CERT, KEY).unwrap();
            tokio_native_tls::TlsAcceptor::from(
                native_tls_crate::TlsAcceptor::new(identity).unwrap(),
            )
        };

        tokio::spawn(async move {
            let (socket, _) = listener.accept().await.unwrap();
            if let Ok(socket) = acceptor.accept(socket).await {
                write_response(socket).await;
            }
        });
        address
    }

    async fn write_response(mut socket: impl AsyncRead + AsyncWrite + Unpin) {
        let mut request = [0; 1024];
        if socket.read(&mut request).await.unwrap_or_default() == 0 {
            return;
        }
        let response = format!(
            "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
            BODY.len(),
            BODY
        );
        socket.write_all(response.as_bytes()).await.unwrap();
        socket.shutdown().await.unwrap();
    }

    async fn exchange(
        builder: reqwest::ClientBuilder,
        host: &str,
    ) -> reqwest::Result<reqwest::Response> {
        let address = server().await;
        builder
            .no_proxy()
            .resolve(host, address)
            .timeout(Duration::from_secs(5))
            .build()
            .unwrap()
            .get(format!("https://{host}:{}/", address.port()))
            .send()
            .await
    }

    #[tokio::test]
    async fn accepts_self_signed_certificate_when_explicitly_enabled() {
        let response = exchange(
            reqwest::Client::builder().tls_danger_accept_invalid_certs(true),
            "localhost",
        )
        .await
        .unwrap();
        assert_eq!(response.text().await.unwrap(), BODY);
    }

    #[tokio::test]
    async fn rejects_certificate_without_configured_roots() {
        let result = exchange(reqwest::Client::builder().tls_certs_only([]), "localhost").await;
        assert!(result.unwrap_err().is_connect());
    }

    #[cfg(feature = "__native-tls")]
    #[tokio::test]
    async fn native_hostname_exception_still_requires_a_trusted_certificate() {
        let builder = || {
            reqwest::Client::builder()
                .tls_backend_native()
                .tls_danger_accept_invalid_hostnames(true)
        };
        let trusted = reqwest::Certificate::from_pem(CERT).unwrap();
        let strict = reqwest::Client::builder()
            .tls_backend_native()
            .tls_certs_only([trusted.clone()]);
        assert!(exchange(strict, "wrong-host.test")
            .await
            .unwrap_err()
            .is_connect());

        let response = exchange(builder().tls_certs_only([trusted]), "wrong-host.test")
            .await
            .unwrap();
        assert_eq!(response.text().await.unwrap(), BODY);

        let result = exchange(builder().tls_certs_only([]), "wrong-host.test").await;
        assert!(result.unwrap_err().is_connect());
    }
}
