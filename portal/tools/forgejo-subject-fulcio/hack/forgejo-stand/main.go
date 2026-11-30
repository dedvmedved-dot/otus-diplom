// Command forgejo-stand is an isolated, offline local stand that exercises the
// REAL Fulcio issuance path with one-time keys.
//
// It:
//  1. generates one-time CA keys (root + intermediate) and one-time OIDC issuer
//     RSA key (all discarded after the run),
//  2. serves an in-process OIDC discovery + JWKS endpoint on 127.0.0.1,
//  3. writes a forgejo-subject Fulcio config,
//  4. launches the actual `fulcio serve` binary (a separate process) with
//     --ca fileca and the one-time chain,
//  5. drives the gRPC CreateSigningCertificate API for a positive case, a set
//     of negative cases, and a "request body must not override claims" case,
//  6. parses each issued leaf INDEPENDENTLY: for the CSR (body-override) case
//     the returned leaf MUST carry exactly one OtherName SAN (the pinned
//     subject) and no CN / DNS SAN / URI SAN. A transport failure (gRPC
//     Unavailable/DeadlineExceeded/etc.) is NOT counted as an expected refusal.
//
// On any failure the child `fulcio serve` process is terminated and the
// one-time keys are removed before exit (no os.Exit before deferred cleanup).
//
// It performs NO dispatch, no deploy/apply, no image push, and touches no
// production keys or issuers. oidc_trust_confirmed stays false (live issuance
// is a separate sign-off).
package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"fmt"
	"math/big"
	"net"
	"net/http"
	"os"
	"os/exec"
	"strings"
	"time"

	"github.com/go-jose/go-jose/v4"
	"github.com/go-jose/go-jose/v4/jwt"
	"github.com/sigstore/fulcio/pkg/generated/protobuf"
	"github.com/sigstore/sigstore/pkg/cryptoutils"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
)

const (
	contractSubject     = "repo:aiopslab/otus-diplom:ref:refs/heads/main"
	contractWorkflow    = "p8c-portal-forgejo-release.yml"
	contractWorkflowRef = "aiopslab/otus-diplom/.forgejo/workflows/p8c-portal-forgejo-release.yml@refs/heads/main"
	audience            = "sigstore"
)

type forgejoClaims struct {
	Workflow    string `json:"workflow"`
	WorkflowRef string `json:"workflow_ref"`
}

type result struct {
	name string
	ok   bool
	note string
}

func main() {
	os.Exit(run())
}

// run performs the whole stand and returns the process exit code. All deferred
// cleanup (child kill + one-time key removal) runs on every return path, so a
// failed run still terminates the child `fulcio serve` process and deletes the
// temporary keys.
func run() int {
	fulcioBin := os.Getenv("FULCIO_BIN")
	if fulcioBin == "" {
		fulcioBin = "/root/fulcio-stand-bin/fulcio"
	}

	workdir, err := os.MkdirTemp("", "forgejo-stand-")
	must(err)
	defer os.RemoveAll(workdir)
	fmt.Printf("workdir: %s\n", workdir)

	// 1. one-time CA keys (root + intermediate).
	rootKey, rootCert := genCA(nil, nil, "forgejo-root-stand")
	intKey, intCert := genCA(rootCert, rootKey, "forgejo-intermediate-stand")
	writeFile(workdir+"/ca.crt", pemCert(intCert)+pemCert(rootCert)) // chain: intermediate, root
	writeFile(workdir+"/ca.key", pemPKCS8Key(intKey))
	fmt.Printf("one-time CA: root CN=%s, intermediate CN=%s\n", rootCert.Subject.CommonName, intCert.Subject.CommonName)

	// 2. one-time OIDC issuer (RSA) + in-process discovery/JWKS server.
	oidcKey, err := rsa.GenerateKey(rand.Reader, 2048)
	must(err)
	issuerURL := startOIDCServer(oidcKey)
	fmt.Printf("one-time OIDC issuer: %s\n", issuerURL)

	// 3. forgejo-subject config.
	writeConfig(workdir+"/config.json", issuerURL)

	// 4. launch the real fulcio binary.
	grpcAddr := "127.0.0.1:18081"
	cmd := exec.Command(fulcioBin, "serve",
		"--config-path", workdir+"/config.json",
		"--ca", "fileca",
		"--fileca-cert", workdir+"/ca.crt",
		"--fileca-key", workdir+"/ca.key",
		"--fileca-key-passwd", "stand-password",
		"--fileca-watch=false",
		"--ct-log-url", "",
		"--grpc-host", "127.0.0.1",
		"--grpc-port", "18081",
		"--host", "127.0.0.1",
		"--port", "18080",
		"--metrics-port", "0",
		"--log_type", "dev",
	)
	logf, err := os.Create(workdir + "/fulcio.log")
	must(err)
	cmd.Stdout = logf
	cmd.Stderr = logf
	must(cmd.Start())
	fmt.Printf("fulcio pid=%d (grpc %s), log=%s\n", cmd.Process.Pid, grpcAddr, workdir+"/fulcio.log")

	// Deferred cleanup runs on EVERY return path (success or failure): terminate
	// the child process, reap it, close the log, then copy evidence out BEFORE
	// the workdir (one-time keys) is removed by the RemoveAll defer above.
	defer func() {
		if cmd.Process != nil {
			_ = cmd.Process.Kill()
			_ = cmd.Wait()
		}
		_ = logf.Close()
		copyEvidence(workdir)
	}()

	conn := dialWithRetry(grpcAddr)
	defer conn.Close()
	client := protobuf.NewCAClient(conn)

	signer, err := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: oidcKey}, nil)
	must(err)

	var results []result

	// --- positive ---
	positiveToken := mint(signer, issuerURL, contractSubject, audience, contractWorkflow, contractWorkflowRef)
	pubBytes, proof := keyAndProof(contractSubject)
	resp, err := client.CreateSigningCertificate(context.Background(), &protobuf.CreateSigningCertificateRequest{
		Credentials: &protobuf.Credentials{Credentials: &protobuf.Credentials_OidcIdentityToken{OidcIdentityToken: positiveToken}},
		Key: &protobuf.CreateSigningCertificateRequest_PublicKeyRequest{PublicKeyRequest: &protobuf.PublicKeyRequest{
			PublicKey: &protobuf.PublicKey{Content: pubBytes}, ProofOfPossession: proof,
		}},
	})
	if err != nil {
		results = append(results, result{"positive issuance", false, err.Error()})
	} else {
		leaf := firstLeaf(resp)
		writeFile(workdir+"/issued-leaf.pem", pemCert(leaf))
		sanOK, sanNote := verifySAN(leaf, workdir)
		results = append(results, result{"positive issuance SAN == " + contractSubject, sanOK, sanNote})
	}

	// --- negatives ---
	evilKey, _ := rsa.GenerateKey(rand.Reader, 2048)
	evilSigner, _ := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: evilKey}, nil)

	negatives := []struct{ name, token string }{
		{"wrong signature", mint(evilSigner, issuerURL, contractSubject, audience, contractWorkflow, contractWorkflowRef)},
		{"wrong iss", mint(signer, "https://evil.example.com/api/actions", contractSubject, audience, contractWorkflow, contractWorkflowRef)},
		{"wrong aud", mint(signer, issuerURL, contractSubject, "other-audience", contractWorkflow, contractWorkflowRef)},
		{"wrong sub", mint(signer, issuerURL, "repo:aiopslab/other-repo:ref:refs/heads/main", audience, contractWorkflow, contractWorkflowRef)},
		{"missing workflow", mint(signer, issuerURL, contractSubject, audience, "", contractWorkflowRef)},
		{"wrong workflow", mint(signer, issuerURL, contractSubject, audience, "other-workflow.yml", contractWorkflowRef)},
		{"missing workflow_ref", mint(signer, issuerURL, contractSubject, audience, contractWorkflow, "")},
		{"wrong workflow_ref (correct workflow)", mint(signer, issuerURL, contractSubject, audience, contractWorkflow, "aiopslab/otus-diplom/.forgejo/workflows/other-workflow.yml@refs/heads/main")},
		{"same sub, different workflow", mint(signer, issuerURL, contractSubject, audience, "other-workflow.yml", "aiopslab/otus-diplom/.forgejo/workflows/other-workflow.yml@refs/heads/main")},
	}
	for _, n := range negatives {
		_, err := client.CreateSigningCertificate(context.Background(), &protobuf.CreateSigningCertificateRequest{
			Credentials: &protobuf.Credentials{Credentials: &protobuf.Credentials_OidcIdentityToken{OidcIdentityToken: n.token}},
			Key: &protobuf.CreateSigningCertificateRequest_PublicKeyRequest{PublicKeyRequest: &protobuf.PublicKeyRequest{
				PublicKey: &protobuf.PublicKey{Content: pubBytes}, ProofOfPossession: proof,
			}},
		})
		refuseOK, note := classifyRefusal(err)
		results = append(results, result{"REFUSE " + n.name, refuseOK, note})
	}

	// --- request body must not override claims (CSR with attacker subject) ---
	attackerCSR := makeCSR("attacker.example.com")
	csrResp, err := client.CreateSigningCertificate(context.Background(), &protobuf.CreateSigningCertificateRequest{
		Credentials: &protobuf.Credentials{Credentials: &protobuf.Credentials_OidcIdentityToken{OidcIdentityToken: positiveToken}},
		Key:         &protobuf.CreateSigningCertificateRequest_CertificateSigningRequest{CertificateSigningRequest: attackerCSR},
	})
	if err != nil {
		results = append(results, result{"body-override issuance", false, err.Error()})
	} else {
		leaf := firstLeaf(csrResp)
		writeFile(workdir+"/issued-csr-leaf.pem", pemCert(leaf))
		ok, note := verifyCSRLeaf(leaf, workdir)
		results = append(results, result{"body-override: CSR-leaf is single OtherName (no CN/DNS)", ok, note})
	}

	// --- summary ---
	fmt.Println()
	fmt.Println("=== RESULTS ===")
	allOK := true
	for _, r := range results {
		status := "PASS"
		if !r.ok {
			status = "FAIL"
			allOK = false
		}
		line := fmt.Sprintf("  [%s] %s", status, r.name)
		if r.note != "" {
			line += " — " + r.note
		}
		fmt.Println(line)
	}
	fmt.Println("===============")
	if !allOK {
		fmt.Println("SOME CHECKS FAILED")
		return 1
	}
	fmt.Println("ALL PASS")
	return 0
}

// --- helpers ---

func must(err error) {
	if err != nil {
		panic(err)
	}
}

func writeFile(path, content string) {
	if err := os.WriteFile(path, []byte(content), 0o600); err != nil {
		panic(err)
	}
}

func copyFile(src, dst string) {
	b, err := os.ReadFile(src)
	must(err)
	if err := os.WriteFile(dst, b, 0o644); err != nil {
		panic(err)
	}
}

// copyEvidence copies the review record (leaf cert, openssl output, fulcio log,
// config) to a persistent location. One-time PRIVATE keys are deliberately NOT
// copied. Missing files (e.g. no issued leaf when the positive case failed) are
// skipped so a failing run still preserves its protocol and log.
func copyEvidence(workdir string) {
	out := os.Getenv("STAND_OUT")
	if out == "" {
		return
	}
	if err := os.MkdirAll(out, 0o755); err != nil {
		fmt.Printf("evidence: MkdirAll: %v\n", err)
		return
	}
	for _, name := range []string{
		"issued-leaf.pem", "openssl-leaf.txt",
		"issued-csr-leaf.pem", "openssl-csr-leaf.txt",
		"fulcio.log", "config.json",
	} {
		src := workdir + "/" + name
		if _, err := os.Stat(src); err == nil {
			copyFile(src, out+"/"+name)
		}
	}
	fmt.Printf("evidence copied to %s\n", out)
}

func pemCert(c *x509.Certificate) string {
	return string(pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: c.Raw}))
}

func pemPKCS8Key(key *rsa.PrivateKey) string {
	der, err := x509.MarshalPKCS8PrivateKey(key)
	must(err)
	return string(pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der}))
}

func genCA(parent *x509.Certificate, parentKey *rsa.PrivateKey, cn string) (*rsa.PrivateKey, *x509.Certificate) {
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	must(err)
	tmpl := &x509.Certificate{
		SerialNumber:          big.NewInt(time.Now().UnixNano()),
		Subject:               pkix.Name{CommonName: cn},
		NotBefore:             time.Now().Add(-time.Hour),
		NotAfter:              time.Now().Add(24 * time.Hour),
		IsCA:                  true,
		BasicConstraintsValid: true,
		KeyUsage:              x509.KeyUsageCertSign | x509.KeyUsageCRLSign | x509.KeyUsageDigitalSignature,
	}
	if parent == nil {
		parent, parentKey = tmpl, key
	} else {
		tmpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageCodeSigning}
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, parent, &key.PublicKey, parentKey)
	must(err)
	cert, err := x509.ParseCertificate(der)
	must(err)
	return key, cert
}

func startOIDCServer(key *rsa.PrivateKey) string {
	jwk := jose.JSONWebKey{Algorithm: string(jose.RS256), Key: &key.PublicKey, KeyID: "stand-kid"}
	mux := http.NewServeMux()
	mux.HandleFunc("/.well-known/openid-configuration", func(w http.ResponseWriter, r *http.Request) {
		issuer := "http://" + r.Host
		json.NewEncoder(w).Encode(map[string]any{
			"issuer":                                issuer,
			"jwks_uri":                              issuer + "/keys",
			"id_token_signing_alg_values_supported": []string{"RS256"},
		})
	})
	mux.HandleFunc("/keys", func(w http.ResponseWriter, r *http.Request) {
		json.NewEncoder(w).Encode(jose.JSONWebKeySet{Keys: []jose.JSONWebKey{jwk}})
	})
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	must(err)
	srv := &http.Server{Handler: mux}
	go srv.Serve(ln)
	return "http://" + ln.Addr().String()
}

func writeConfig(path, issuerURL string) {
	cfg := map[string]any{
		"OIDCIssuers": map[string]any{
			issuerURL: map[string]any{
				"IssuerURL":   issuerURL,
				"ClientID":    audience,
				"Type":        "forgejo-subject",
				"Subject":     contractSubject,
				"Workflow":    contractWorkflow,
				"WorkflowRef": contractWorkflowRef,
			},
		},
	}
	b, err := json.Marshal(cfg)
	must(err)
	writeFile(path, string(b))
}

func dialWithRetry(addr string) *grpc.ClientConn {
	var conn *grpc.ClientConn
	var err error
	for i := 0; i < 50; i++ {
		ctx, cancel := context.WithTimeout(context.Background(), 500*time.Millisecond)
		conn, err = grpc.DialContext(ctx, addr, grpc.WithTransportCredentials(insecure.NewCredentials()), grpc.WithBlock())
		cancel()
		if err == nil {
			return conn
		}
		time.Sleep(300 * time.Millisecond)
	}
	panic(fmt.Sprintf("could not connect to fulcio at %s: %v", addr, err))
}

// classifyRefusal distinguishes an EXPECTED issuance refusal (a gRPC status
// error carrying a client-error code the CA uses to reject a bad identity) from
// a TRANSPORT failure (connection refused, deadline, server crash, or a
// non-gRPC error). Only an expected refusal counts as a PASS for a negative
// case; anything else (including an unexpected success) is a FAIL so that a
// transport outage can never masquerade as a verified refusal.
func classifyRefusal(err error) (refused bool, note string) {
	if err == nil {
		return false, "issuance unexpectedly SUCCEEDED (expected refusal)"
	}
	st, ok := status.FromError(err)
	if !ok {
		return false, "transport/other error (not a gRPC status): " + err.Error()
	}
	switch st.Code() {
	case codes.InvalidArgument, codes.Unauthenticated, codes.PermissionDenied, codes.FailedPrecondition:
		return true, "expected refusal: code=" + st.Code().String()
	default:
		return false, "transport/server failure (not a valid refusal): code=" + st.Code().String()
	}
}

func mint(signer jose.Signer, iss, sub, aud, workflow, workflowRef string) string {
	tok, err := jwt.Signed(signer).Claims(jwt.Claims{
		Issuer:   iss,
		IssuedAt: jwt.NewNumericDate(time.Now()),
		Expiry:   jwt.NewNumericDate(time.Now().Add(30 * time.Minute)),
		Subject:  sub,
		Audience: jwt.Audience{aud},
	}).Claims(forgejoClaims{Workflow: workflow, WorkflowRef: workflowRef}).Serialize()
	must(err)
	return tok
}

func keyAndProof(subject string) (string, []byte) {
	priv, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	must(err)
	pubBytes, err := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	must(err)
	hash := sha256.Sum256([]byte(subject))
	proof, err := ecdsa.SignASN1(rand.Reader, priv, hash[:])
	must(err)
	return string(cryptoutils.PEMEncode(cryptoutils.PublicKeyPEMType, pubBytes)), proof
}

func firstLeaf(resp *protobuf.SigningCertificate) *x509.Certificate {
	var chain *protobuf.CertificateChain
	if resp.GetSignedCertificateDetachedSct() != nil {
		chain = resp.GetSignedCertificateDetachedSct().Chain
	} else if resp.GetSignedCertificateEmbeddedSct() != nil {
		chain = resp.GetSignedCertificateEmbeddedSct().Chain
	} else {
		panic("no chain in response")
	}
	block, _ := pem.Decode([]byte(chain.Certificates[0]))
	c, err := x509.ParseCertificate(block.Bytes)
	must(err)
	return c
}

func verifySAN(leaf *x509.Certificate, workdir string) (bool, string) {
	// Independent check 1: cryptoutils (OtherName SAN).
	otherName, err := cryptoutils.UnmarshalOtherNameSAN(leaf.Extensions)
	if err != nil {
		return false, "no OtherName SAN: " + err.Error()
	}
	if otherName != contractSubject {
		return false, fmt.Sprintf("SAN=%q want %q", otherName, contractSubject)
	}
	if len(leaf.URIs) != 0 {
		return false, fmt.Sprintf("unexpected URI SANs: %v", leaf.URIs)
	}

	// Independent check 2: openssl x509 -noout -text.
	out, err := exec.Command("openssl", "x509", "-in", workdir+"/issued-leaf.pem", "-noout", "-text").CombinedOutput()
	if err != nil {
		return false, "openssl failed: " + err.Error()
	}
	writeFile(workdir+"/openssl-leaf.txt", string(out))
	if !strings.Contains(string(out), contractSubject) {
		return false, "openssl output does not contain the pinned subject"
	}
	return true, "OtherName SAN == " + contractSubject + " (cryptoutils + openssl)"
}

// verifyCSRLeaf parses the leaf returned for the CSR (body-override) case and
// requires it to carry EXACTLY one OtherName SAN (the pinned subject) with no
// CN, no DNS SAN and no URI SAN — proving the attacker-controlled CSR subject /
// DNS names did not leak into the issued certificate. This is the check the
// previous stand omitted (it only tested err == nil, a false PASS).
func verifyCSRLeaf(leaf *x509.Certificate, workdir string) (bool, string) {
	// Exactly one OtherName SAN. UnmarshalOtherNameSAN returns an error for zero
	// or more-than-one OtherName, so a single match is enforced structurally.
	otherName, err := cryptoutils.UnmarshalOtherNameSAN(leaf.Extensions)
	if err != nil {
		return false, "no/exactly-one OtherName check failed: " + err.Error()
	}
	if otherName != contractSubject {
		return false, fmt.Sprintf("SAN=%q want %q", otherName, contractSubject)
	}
	if leaf.Subject.CommonName != "" {
		return false, fmt.Sprintf("CSR CommonName leaked into certificate: %q", leaf.Subject.CommonName)
	}
	if len(leaf.DNSNames) != 0 {
		return false, fmt.Sprintf("CSR DNS SAN leaked into certificate: %v", leaf.DNSNames)
	}
	if len(leaf.URIs) != 0 {
		return false, fmt.Sprintf("unexpected URI SANs: %v", leaf.URIs)
	}

	// Independent openssl parse of the CSR leaf.
	out, err := exec.Command("openssl", "x509", "-in", workdir+"/issued-csr-leaf.pem", "-noout", "-text").CombinedOutput()
	if err != nil {
		return false, "openssl failed on CSR leaf: " + err.Error()
	}
	writeFile(workdir+"/openssl-csr-leaf.txt", string(out))
	if !strings.Contains(string(out), contractSubject) {
		return false, "openssl output does not contain the pinned subject"
	}
	if strings.Contains(string(out), "attacker.example.com") {
		return false, "attacker CSR subject/DNS leaked into leaf (openssl)"
	}
	return true, "CSR-leaf: single OtherName SAN == " + contractSubject + ", no CN/DNS/URI (cryptoutils + openssl)"
}

func makeCSR(cn string) []byte {
	priv, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	must(err)
	tmpl := &x509.CertificateRequest{Subject: pkix.Name{CommonName: cn}, DNSNames: []string{cn}}
	der, err := x509.CreateCertificateRequest(rand.Reader, tmpl, priv)
	must(err)
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE REQUEST", Bytes: der})
}
