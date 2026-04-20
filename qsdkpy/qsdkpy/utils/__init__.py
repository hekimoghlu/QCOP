from .utils import CommProtocolConfig,comm_protocol_encode,comm_protocol_decode

try:
    from .utils import convert_vqcircuit_to_originbis,convert_originbis_to_vqcircuit,convert_qprog_to_originbis,convert_originbis_to_qprog
    from .utils import convert_vqcircuit_with_run_config_to_bytes,convert_vqc_with_run_config_bytes_to_vqcircuit,convert_vqc_with_run_config_bytes_to_config
except ImportError as e:
    import warnings
    warnings.warn(f"{e}", ImportWarning)
    convert_vqcircuit_to_originbis = None
    convert_originbis_to_vqcircuit = None
    convert_qprog_to_originbis = None
    convert_originbis_to_qprog = None
    convert_vqcircuit_with_run_config_to_bytes = None
    convert_vqc_with_run_config_bytes_to_vqcircuit = None
    convert_vqc_with_run_config_bytes_to_config = None

