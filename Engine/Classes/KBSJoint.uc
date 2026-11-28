//=============================================================================
// The Ball-and-Socket joint class.
//=============================================================================

#exec Texture Import File=Textures\KBSJoint.dds Name=S_KBSJoint Mips=Off MASKED=1

class KBSJoint extends KConstraint
    native
    placeable;

defaultproperties
{
	Texture=S_KBSJoint
	DrawScale=0.25
}