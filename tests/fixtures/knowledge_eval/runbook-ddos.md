# DDoS Mitigation Runbook

Standard operating procedure for volumetric DDoS attacks on ingress gateways.

## Detection

Alerts trigger when ingress throughput exceeds 5 Gbps for more than two consecutive minutes.

## Mitigation

Activate the scrubbing center redirect and announce the customer /24 prefix via BGP community 65001:911.

## Escalation

Page the network security on-call engineer if packet loss remains above 5% after ten minutes.
