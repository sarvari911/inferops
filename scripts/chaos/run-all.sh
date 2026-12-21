#!/bin/bash
# Chaos Engineering Experiments for InferOps
# Usage: ./run-all.sh <region> [--dry-run]
# Regions: us, in

set -euo pipefail

REGION="${1:-}"
DRY_RUN="${2:-}"

if [[ -z "$REGION" ]]; then
    echo "Usage: $0 <region> [--dry-run]"
    echo "Regions: us, in"
    exit 1
fi

if [[ "$REGION" != "us" && "$REGION" != "in" ]]; then
    echo "Invalid region: $REGION. Must be 'us' or 'in'"
    exit 1
fi

CLUSTER_NAME="inferops-${REGION}"
NAMESPACE="inferops"

echo "=== InferOps Chaos Experiments ==="
echo "Region: $REGION"
echo "Cluster: $CLUSTER_NAME"
echo "Dry run: ${DRY_RUN:-false}"
echo ""

# Function to run kubectl with context
k() {
    kubectl --context "kind-${CLUSTER_NAME}" -n "$NAMESPACE" "$@"
}

# Function to run experiment
run_experiment() {
    local name="$1"
    local cmd="$2"
    
    echo "----------------------------------------"
    echo "Experiment: $name"
    echo "Command: $cmd"
    echo "----------------------------------------"
    
    if [[ "$DRY_RUN" == "--dry-run" ]]; then
        echo "[DRY RUN] Would execute: $cmd"
        return 0
    fi
    
    eval "$cmd"
    echo "Experiment completed: $name"
    echo ""
}
# Experiment 1: Kill simulator pod (regional failure)
experiment_kill_simulator() {
    local target_region="$1"
    local deployment="sim-${target_region}"
    
    run_experiment "Kill $target_region simulator" "
        echo 'Scaling down $deployment to 0 replicas...'
        k scale deployment/$deployment --replicas=0
        sleep 10
        echo 'Checking gateway health...'
        k exec deployment/gateway -- curl -s http://localhost:8000/healthz | jq .
        echo 'Scaling $deployment back to 1 replica...'
        k scale deployment/$deployment --replicas=1
        k wait --for=condition=available deployment/$deployment --timeout=120s
    "
}

# Experiment 2: Network partition (block traffic to simulator)
experiment_network_partition() {
    local target_region="$1"
    local deployment="sim-${target_region}"
    
    run_experiment "Network partition to $target_region" "
        echo 'Applying network policy to block gateway -> $deployment...'
        cat <<EOF | k apply -f -
        apiVersion: networking.k8s.io/v1
        kind: NetworkPolicy
        metadata:
          name: chaos-block-$target_region
          namespace: $NAMESPACE
        spec:
          podSelector:
            matchLabels:
              app: inference-sim
              region: $target_region
          policyTypes:
            - Ingress
          ingress: []
        EOF
        sleep 15
        echo 'Checking gateway health...'
        k exec deployment/gateway -- curl -s http://localhost:8000/healthz | jq .
        echo 'Removing network policy...'
        k delete networkpolicy chaos-block-$target_region
        sleep 5
    "
}

# Experiment 3: CPU stress on simulator
experiment_cpu_stress() {
    local target_region="$1"
    local deployment="sim-${target_region}"
    
    run_experiment "CPU stress on $target_region simulator" "
        echo 'Starting CPU stress on $deployment...'
        POD=\$(k get pods -l app=inference-sim,region=$target_region -o jsonpath='{.items[0].metadata.name}')
        k exec \$POD -- sh -c 'timeout 30 yes > /dev/null &' &
        sleep 20
        echo 'Checking gateway health...'
        k exec deployment/gateway -- curl -s http://localhost:8000/healthz | jq .
        echo 'Stopping CPU stress...'
        k exec \$POD -- pkill -f 'yes > /dev/null'
        sleep 5
    "
}
# Experiment 4: Memory pressure on simulator
experiment_memory_pressure() {
    local target_region="$1"
    local deployment="sim-${target_region}"
    
    run_experiment "Memory pressure on $target_region simulator" "
        echo 'Creating memory pressure on $deployment...'
        POD=\$(k get pods -l app=inference-sim,region=$target_region -o jsonpath='{.items[0].metadata.name}')
        k exec \$POD -- sh -c 'timeout 30 python3 -c \"a=[0]*10000000; time.sleep(30)\" &' &
        sleep 20
        echo 'Checking gateway health...'
        k exec deployment/gateway -- curl -s http://localhost:8000/healthz | jq .
        echo 'Stopping memory pressure...'
        k exec \$POD -- pkill -f 'python3 -c'
        sleep 5
    "
}

# Experiment 5: Kill gateway pod
experiment_kill_gateway() {
    run_experiment "Kill gateway pod" "
        echo 'Deleting gateway pod...'
        POD=\$(k get pods -l app=gateway -o jsonpath='{.items[0].metadata.name}')
        k delete pod \$POD
        sleep 10
        echo 'Checking new gateway pod...'
        k wait --for=condition=ready pod -l app=gateway --timeout=120s
        k exec deployment/gateway -- curl -s http://localhost:8000/healthz | jq .
    "
}

# Experiment 6: Simulator latency injection
experiment_latency_injection() {
    local target_region="$1"
    
    run_experiment "Latency injection on $target_region" "
        echo 'Injecting 5s latency on $target_region simulator via admin endpoint...'
        ADMIN_KEY=\$(k get secret inferops-secrets -o jsonpath='{.data.ADMIN_API_KEY}' | base64 -d)
        POD=\$(k get pods -l app=inference-sim,region=$target_region -o jsonpath='{.items[0].metadata.name}')
        k exec \$POD -- curl -s -X POST http://localhost:8000/admin/fault \
            -H \"Content-Type: application/json\" \
            -H \"X-Admin-Key: \$ADMIN_KEY\" \
            -d '{\"ttft_ms\": 5000}'
        sleep 10
        echo 'Checking gateway routing...'
        for i in {1..5}; do
            k exec deployment/gateway -- curl -s -X POST http://localhost:8000/v1/chat/completions \
                -H 'Content-Type: application/json' \
                -d '{\"messages\":[{\"role\":\"user\",\"content\":\"test\"}],\"max_tokens\":5}' | jq -r '.headers.\"x-served-by\"'
        done
        echo 'Removing latency injection...'
        k exec \$POD -- curl -s -X POST http://localhost:8000/admin/fault \
            -H \"Content-Type: application/json\" \
            -H \"X-Admin-Key: \$ADMIN_KEY\" \
            -d '{\"ttft_ms\": 120}'
    "
}

# Main experiment runner
main() {
    echo "Starting chaos experiments for region: $REGION"
    echo "Target cluster: kind-$CLUSTER_NAME"
    echo ""
    
    # Verify cluster access
    if ! k get nodes >/dev/null 2>&1; then
        echo "ERROR: Cannot access cluster kind-$CLUSTER_NAME"
        echo "Make sure the cluster exists and kubectl context is configured."
        exit 1
    fi
    
    # Verify deployments exist
    for dep in gateway sim-us sim-in; do
        if ! k get deployment $dep >/dev/null 2>&1; then
            echo "ERROR: Deployment $dep not found in namespace $NAMESPACE"
            exit 1
        fi
    done
    
    echo "Pre-flight checks passed. Starting experiments..."
    echo ""
    
    # Run experiments
    experiment_kill_simulator "$REGION"
    experiment_network_partition "$REGION"
    experiment_cpu_stress "$REGION"
    experiment_memory_pressure "$REGION"
    experiment_kill_gateway
    experiment_latency_injection "$REGION"
    
    echo "=== All experiments completed ==="
    echo ""
    echo "Summary:"
    echo "- Regional failure (kill sim-$REGION): Tested"
    echo "- Network partition (block sim-$REGION): Tested"
    echo "- CPU stress (sim-$REGION): Tested"
    echo "- Memory pressure (sim-$REGION): Tested"
    echo "- Gateway failure: Tested"
    echo "- Latency injection (sim-$REGION): Tested"
    echo ""
    echo "Check Prometheus/Grafana for metrics and alerts."
}

main "$@"