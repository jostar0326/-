import re
from file_handlers.uvar.uvar_handler import UvarHandler
from file_handlers.rsz.rsz_handler import RszHandler
from file_handlers.msg.msg_handler import MsgHandler
from file_handlers.cfil.cfil_handler import CfilHandler
from file_handlers.motbank.motbank_handler import MotbankHandler
from file_handlers.mcambank.mcambank_handler import McambankHandler
from file_handlers.mdf.mdf_handler import MdfHandler
from file_handlers.tex.tex_handler import TexHandler
from file_handlers.tex.dds_handler import DdsHandler
from file_handlers.mesh.mesh_handler import MeshHandler
from file_handlers.stmesh.stmesh_handler import StmeshHandler
from file_handlers.sdftex.sdftex_handler import SdfTexHandler
from file_handlers.sdf.sdf_handler import SdfHandler
from file_handlers.sound.sound_handler import SoundHandler
from file_handlers.clip.clip_handler import ClipHandler
from file_handlers.bhvt.bhvt_handler import BhvtHandler
from file_handlers.fchar.fchar_handler import FcharHandler
from file_handlers.motion.motion_handler import MotionHandler
from file_handlers.jcns.jcns_handler import JcnsHandler
from file_handlers.skeleton.skeleton_handler import SkeletonHandler
from file_handlers.maba.maba_handler import MabaHandler
from file_handlers.uvs.uvs_handler import UvsHandler
from file_handlers.htex.htex_handler import HtexHandler
from file_handlers.gui.gui_handler import GuiHandler
from file_handlers.gcf.gcf_handler import GcfHandler
from file_handlers.gcp.gcp_handler import GcpHandler
from file_handlers.efcsv.efcsv_handler import EfcsvHandler
from file_handlers.ift.ift_handler import IftHandler
from file_handlers.oft.oft_handler import OftHandler
from file_handlers.rcol.rcol_handler import RcolHandler
from file_handlers.fol.fol_handler import FolHandler
from file_handlers.rtex.rtex_handler import RtexHandler
from file_handlers.efx.efx_handler import EfxHandler
from file_handlers.mmtr.mmtr_handler import MmtrHandler
from file_handlers.wel.wel_handler import WelHandler
from file_handlers.mov.mov_handler import MovHandler
from file_handlers.wcc.wcc_handler import WccHandler


def is_handler_type(handler, class_name: str) -> bool:
    return any(cls.__name__ == class_name for cls in type(handler).__mro__)


def _handler_classes():
    yield UvarHandler
    yield RszHandler
    yield MsgHandler
    yield CfilHandler
    yield MotbankHandler
    yield McambankHandler
    yield MdfHandler
    yield TexHandler
    yield DdsHandler
    yield MeshHandler
    yield StmeshHandler
    yield SdfTexHandler
    yield SdfHandler
    yield SoundHandler
    yield ClipHandler
    yield BhvtHandler
    yield FcharHandler
    yield MotionHandler
    yield JcnsHandler
    yield SkeletonHandler
    yield MabaHandler
    yield UvsHandler
    yield HtexHandler
    yield GuiHandler
    yield GcfHandler
    yield GcpHandler
    yield IftHandler
    yield OftHandler
    yield RcolHandler
    yield FolHandler
    yield RtexHandler
    yield EfxHandler


def get_handler_for_data(data: bytes, filename: str = ""):
    fn = filename.lower()
    if re.search(r"\.mmtr\.\d+(?:\.[^.]+)*$", fn):
        return MmtrHandler()
    if re.search(r"\.wel\.\d+(?:\.[^.]+)*$", fn):
        return WelHandler()
    if re.search(r"\.mov\.\d+(?:\.[^.]+)*$", fn):
        return MovHandler()
    if re.search(r"\.efcsv\.\d+(?:\.[^.]+)*$", fn):
        return EfcsvHandler()
    if re.search(r"\.(?:wcc|wcp|wcst|wgs|wss|wcsw|wcss|wcsa|wcsf|wcbk|wcggp|wcgp|wcja|wcjm|wcjmv|wcjr|wcmo|wcms|wcmsw"
                 r"|wcmts|wcr|wcrb|wcrd|wcswn|wcta|wcv|amix|swms|wfa|wms|wpi|wtos|wtot)(?:\.\d+)?(?:\.[^.]+)*$", fn):
        return WccHandler()
    for handler_class in _handler_classes():
        if handler_class.can_handle(data):
            return handler_class()
    raise ValueError("Unsupported file type")
