import React, { useEffect, useState } from "react";
import {
  Form,
  FormGroup,
  TextInput,
  FormSelect,
  FormSelectOption,
  Checkbox,
  HelperText,
  HelperTextItem,
  Label,
  LabelGroup,
  ExpandableSection,
} from "@patternfly/react-core";
import {
  CheckCircleIcon,
  ExclamationCircleIcon,
} from "@patternfly/react-icons";
import ModalWithFormLayout from "src/components/layouts/ModalWithFormLayout";
import { useCreateWorkloadMutation } from "src/services/rpcWorkloads";
import { useGetBackendsQuery } from "src/services/rpcBackends";
import { WorkloadType, BackendType } from "src/utils/datatypes/globalDataTypes";

interface AddWorkloadProps {
  isOpen: boolean;
  onClose: () => void;
}

const ALL_BACKENDS = Object.values(BackendType);

const AddWorkload: React.FC<AddWorkloadProps> = ({ isOpen, onClose }) => {
  const [displayName, setDisplayName] = useState("");
  const [ipaPrincipal, setIpaPrincipal] = useState("");
  const [workloadType, setWorkloadType] = useState(WorkloadType.SERVICE);
  const [selectedBackends, setSelectedBackends] = useState<BackendType[]>([]);
  const [staleTtl, setStaleTtl] = useState("3600");
  const [keylimeAgentUuid, setKeylimeAgentUuid] = useState("");
  const [artifactRef, setArtifactRef] = useState("");
  const [metadataExpanded, setMetadataExpanded] = useState(false);

  const { data: liveBackends } = useGetBackendsQuery(undefined, {
    skip: !isOpen,
  });
  const [createWorkload, { isLoading }] = useCreateWorkloadMutation();

  const healthyBackends = liveBackends
    ? Object.entries(liveBackends)
        .filter(([, info]) => info.healthy)
        .map(([name]) => name as BackendType)
    : [];

  useEffect(() => {
    if (isOpen && healthyBackends.length > 0 && selectedBackends.length === 0) {
      setSelectedBackends([...healthyBackends]);
    }
  }, [isOpen, healthyBackends.length]);

  const toggleBackend = (bt: BackendType) => {
    setSelectedBackends((prev) =>
      prev.includes(bt) ? prev.filter((b) => b !== bt) : [...prev, bt]
    );
  };

  const canSubmit =
    displayName.trim() !== "" &&
    ipaPrincipal.trim() !== "" &&
    selectedBackends.length > 0;

  const handleSubmit = async () => {
    if (!canSubmit) return;
    const metadata: Record<string, unknown> = {};
    if (
      selectedBackends.includes(BackendType.KEYLIME) &&
      keylimeAgentUuid.trim()
    ) {
      metadata.keylime_agent_uuid = keylimeAgentUuid.trim();
    }
    if (selectedBackends.includes(BackendType.COSIGN) && artifactRef.trim()) {
      metadata.artifact_ref = artifactRef.trim();
    }
    try {
      await createWorkload({
        display_name: displayName.trim(),
        ipa_principal: ipaPrincipal.trim(),
        workload_type: workloadType,
        backend_types: selectedBackends,
        stale_ttl_seconds: Number(staleTtl) || 3600,
        metadata: Object.keys(metadata).length > 0 ? metadata : undefined,
      }).unwrap();
      resetForm();
      onClose();
    } catch {
      // RTK Query caches the error state on the mutation; modal stays open
    }
  };

  const resetForm = () => {
    setDisplayName("");
    setIpaPrincipal("");
    setWorkloadType(WorkloadType.SERVICE);
    setSelectedBackends([]);
    setStaleTtl("3600");
    setKeylimeAgentUuid("");
    setArtifactRef("");
    setMetadataExpanded(false);
  };

  const handleClose = () => {
    resetForm();
    onClose();
  };

  const needsKeylimeFields = selectedBackends.includes(BackendType.KEYLIME);
  const needsCosignFields = selectedBackends.includes(BackendType.COSIGN);
  const showMetadata = needsKeylimeFields || needsCosignFields;

  return (
    <ModalWithFormLayout
      title="Register Workload"
      isOpen={isOpen}
      onClose={handleClose}
      onSubmit={handleSubmit}
      submitLabel="Register Workload"
      isSubmitDisabled={!canSubmit || isLoading}
    >
      <Form>
        <FormGroup label="Display Name" isRequired fieldId="display-name">
          <TextInput
            id="display-name"
            value={displayName}
            onChange={(_evt, val) => setDisplayName(val)}
            aria-label="Display Name"
          />
        </FormGroup>
        <FormGroup label="IPA Principal" isRequired fieldId="ipa-principal">
          <TextInput
            id="ipa-principal"
            value={ipaPrincipal}
            onChange={(_evt, val) => setIpaPrincipal(val)}
            placeholder="host/fqdn@REALM"
            aria-label="IPA Principal"
          />
        </FormGroup>
        <FormGroup label="Workload Type" fieldId="workload-type">
          <FormSelect
            id="workload-type"
            value={workloadType}
            onChange={(_evt, val) => setWorkloadType(val as WorkloadType)}
          >
            {Object.values(WorkloadType).map((t) => (
              <FormSelectOption key={t} value={t} label={t} />
            ))}
          </FormSelect>
        </FormGroup>
        <FormGroup
          label="Attestation Backends"
          isRequired
          fieldId="backend-types"
        >
          {selectedBackends.length > 0 && (
            <LabelGroup style={{ marginBottom: "8px" }}>
              {selectedBackends.map((bt) => (
                <Label
                  key={bt}
                  color={healthyBackends.includes(bt) ? "green" : "grey"}
                  onClose={() => toggleBackend(bt)}
                  icon={
                    healthyBackends.includes(bt) ? (
                      <CheckCircleIcon />
                    ) : undefined
                  }
                >
                  {bt}
                </Label>
              ))}
            </LabelGroup>
          )}
          {ALL_BACKENDS.map((bt) => {
            const isLive = liveBackends && bt in liveBackends;
            const isHealthy = healthyBackends.includes(bt);
            return (
              <Checkbox
                key={bt}
                id={`backend-${bt}`}
                label={
                  <span>
                    {bt}
                    {isLive && (
                      <>
                        {" "}
                        {isHealthy ? (
                          <CheckCircleIcon color="var(--pf-t--global--color--status--success--default)" />
                        ) : (
                          <ExclamationCircleIcon color="var(--pf-t--global--color--status--danger--default)" />
                        )}
                      </>
                    )}
                  </span>
                }
                isChecked={selectedBackends.includes(bt)}
                onChange={() => toggleBackend(bt)}
              />
            );
          })}
          <HelperText>
            <HelperTextItem>
              Select backends for attestation. Green = healthy and running.
            </HelperTextItem>
          </HelperText>
        </FormGroup>
        <FormGroup label="Stale TTL (seconds)" fieldId="stale-ttl">
          <TextInput
            id="stale-ttl"
            type="number"
            value={staleTtl}
            onChange={(_evt, val) => setStaleTtl(val)}
          />
        </FormGroup>
        {showMetadata && (
          <ExpandableSection
            toggleText="Backend metadata"
            isExpanded={metadataExpanded}
            onToggle={(_evt, expanded) => setMetadataExpanded(expanded)}
          >
            {needsKeylimeFields && (
              <FormGroup
                label="Keylime Agent UUID"
                fieldId="keylime-agent-uuid"
              >
                <TextInput
                  id="keylime-agent-uuid"
                  value={keylimeAgentUuid}
                  onChange={(_evt, val) => setKeylimeAgentUuid(val)}
                  placeholder="d12345ab-..."
                  aria-label="Keylime Agent UUID"
                />
                <HelperText>
                  <HelperTextItem>
                    UUID of the Keylime agent on the target host
                  </HelperTextItem>
                </HelperText>
              </FormGroup>
            )}
            {needsCosignFields && (
              <FormGroup label="Container Image Ref" fieldId="artifact-ref">
                <TextInput
                  id="artifact-ref"
                  value={artifactRef}
                  onChange={(_evt, val) => setArtifactRef(val)}
                  placeholder="quay.io/org/image:tag"
                  aria-label="Container Image Reference"
                />
                <HelperText>
                  <HelperTextItem>
                    Signed container image reference for cosign verification
                  </HelperTextItem>
                </HelperText>
              </FormGroup>
            )}
          </ExpandableSection>
        )}
      </Form>
    </ModalWithFormLayout>
  );
};

export default AddWorkload;
