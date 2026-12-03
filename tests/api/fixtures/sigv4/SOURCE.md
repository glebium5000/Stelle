# AWS Signature Version 4 test suite

AWS's published test vectors for Signature Version 4, used by `tests/api/test_sigv4.py`.

- Source: the `tests/unit/auth/aws4_testsuite` folder of the botocore 1.44.18 source distribution on PyPI, which copies AWS's suite from `awslabs/aws-c-auth` (`tests/aws-sig-v4-test-suite`, v0.3.15).
- Licence: Apache-2.0. `LICENSE` and `NOTICE` are the files that come with the suite.
- Copied unchanged. Each case has the raw request (`.req`), the canonical request (`.creq`), the string to sign (`.sts`), the `Authorization` header (`.authz`) and the signed request (`.sreq`).
- Credentials for every case: access key `AKIDEXAMPLE`, secret key `wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY`, region `us-east-1`, service `service`, time `20150830T123600Z`.
